"""
FarmPulse Malawi — Mlimi AI Autonomous Agronomic Engine v5
Trilingual (English, Chichewa & Tumbuka), live-telemetry-grounded agricultural
intelligence copilot with optional Gemini API hybrid reasoning and zero-cost
verified local fallback.
"""

import json
import logging
import re
from decimal import Decimal
from django.conf import settings
import requests

from farms.models import Crop
from planner.models import Plan, InputCostBenchmark, SeasonalInputCost
from planner.engine import get_crop_benchmarks
from climate.models import District, WeatherStation, WeatherForecast, DailyWeatherObservation, ClimateRecord
from climate.services import analyze_10yr_and_predict, analyze_forecast_dry_spells
from market.models import CropPrice, DailyMarketPrice, TransportCost
from journey.models import SeasonJourney
from .models import SatelliteParcel, SatelliteObservation, ParametricInsurancePolicy
from .mlimi_knowledge import (
    is_greeting_or_meta,
    is_short_followup,
    has_agri_signal,
    is_clearly_non_agri,
    match_knowledge_entry,
)

logger = logging.getLogger(__name__)


CROP_ALIASES = {
    'maize': ['maize', 'chimanga', 'ngoma', 'corn', 'sc403', 'sc 403', 'mh36', 'dkc'],
    'groundnuts': ['groundnut', 'groundnuts', 'mtedza', 'syaba', 'cg7', 'baka', 'peanut'],
    'soybeans': ['soybean', 'soybeans', 'soya', 'soy', 'tikolore', 'makwacha'],
    'common-beans': ['common bean', 'beans', 'bean', 'nyemba', 'kholophethe', 'nanyati', 'maluwa'],
    'cassava': ['cassava', 'chinangwa', 'mayawu', 'sauti', 'manyokola'],
    'rice': ['rice', 'mpunga', 'kilombero'],
    'sorghum': ['sorghum', 'mapira', 'pilira'],
    'tobacco': ['tobacco', 'fodya', 'burley'],
}


class MlimiAIEngine:
    """
    Context-aware agricultural intelligence copilot calibrated for Malawian smallholders,
    commercial growers, and Agricultural Extension Development Officers (AEDOs).
    """

    def __init__(self, farm=None, user=None, history=None):
        self.farm = farm
        self.user = user
        self.history = history or []
        self.context = self._build_farm_context()

    def _compute_dry_spell_for_policy(self, policy):
        station = policy.station
        if not station and policy.farm_id and policy.farm.district_id:
            station = WeatherStation.objects.filter(district=policy.farm.district, is_active=True).first()
        if station:
            obs = list(
                DailyWeatherObservation.objects.filter(
                    station=station,
                    date__gte=policy.trigger_window_start,
                    date__lte=policy.trigger_window_end,
                ).order_by('date')
            )
            if not obs:
                obs = list(DailyWeatherObservation.objects.filter(station=station).order_by('-date')[:30])
                obs.reverse()
            if obs:
                streak = 0
                max_streak = 0
                for o in obs:
                    rain = o.rainfall_mm if o.rainfall_mm is not None else Decimal('0.0')
                    if rain < Decimal('1.5'):
                        streak += 1
                        max_streak = max(max_streak, streak)
                    else:
                        streak = 0
                return max_streak, station.name
        return int(policy.observed_dry_spell_days or 0), 'Policy Snapshot'

    def _build_farm_context(self):
        """Assemble live farm facts, unified break-evens, weather, satellite, insurance & markets."""
        ctx = {
            'farm_name': 'Your Farm',
            'district': 'Lilongwe',
            'district_slug': 'lilongwe',
            'soil': 'Sandy Loam',
            'soil_ph': None,
            'land_ha': 2.5,
            'budget_mwk': 450000.0,
            'irrigation': 'Rain-fed',
            'active_plan': None,
            'active_journey': None,
            'break_evens': {},
            'input_prices': {},
            'recent_weather': None,
            'climate_outlook': None,
            'forecast_risk': None,
            'market_prices': {},
            'arbitrage': None,
            'insurance': None,
            'satellite': None,
        }

        dist_obj = None
        if self.farm:
            ctx['farm_name'] = self.farm.name
            ctx['land_ha'] = float(self.farm.total_land_ha)
            ctx['soil'] = self.farm.get_soil_type_display()
            ctx['soil_ph'] = float(self.farm.soil_ph) if self.farm.soil_ph is not None else None
            ctx['irrigation'] = self.farm.get_irrigation_type_display()
            ctx['budget_mwk'] = float(self.farm.seasonal_budget_mwk or 450000)
            if self.farm.district_id:
                dist_obj = self.farm.district
                ctx['district'] = dist_obj.name
                ctx['district_slug'] = dist_obj.slug
            elif self.farm.location_description:
                ctx['district'] = self.farm.location_description.split(',')[0].strip()
                dist_obj = District.objects.filter(name__icontains=ctx['district']).first()
                if dist_obj:
                    ctx['district_slug'] = dist_obj.slug

            # Active Plan & Break-Evens
            active_plan = Plan.objects.filter(farm=self.farm).order_by('-created_at').first()
            if active_plan:
                ctx['active_plan'] = active_plan.name
                for item in active_plan.items.select_related('crop').all():
                    ctx['break_evens'][item.crop.slug] = {
                        'crop': item.crop.name,
                        'area': float(item.area_ha),
                        'be_price': float(item.break_even_price_mwk_per_kg),
                        'est_margin': float(item.expected_gross_margin_mwk),
                        'est_yield': float(item.expected_yield_kg_total),
                        'source': f"Plan: {active_plan.name}",
                    }

            # Active SeasonJourney
            try:
                j = (
                    SeasonJourney.objects.filter(farm=self.farm, status='active').order_by('-activated_at').first()
                    or SeasonJourney.objects.filter(farm=self.farm).order_by('-activated_at').first()
                )
                if j:
                    ctx['active_journey'] = {
                        'season_label': j.season_label,
                        'status': j.get_status_display(),
                        'stage': getattr(j, 'current_stage', '') or j.get_status_display(),
                        'checkins_count': j.checkins.count() if hasattr(j, 'checkins') else 0,
                    }
            except Exception:
                pass

            # Real Parametric Insurance Policy
            try:
                pol = ParametricInsurancePolicy.objects.select_related('crop', 'station', 'farm', 'farm__district').filter(farm=self.farm).first()
                if pol:
                    obs_days, src_name = self._compute_dry_spell_for_policy(pol)
                    ctx['insurance'] = {
                        'policy_number': pol.policy_number,
                        'crop': pol.crop.name,
                        'coverage_ha': float(pol.coverage_ha),
                        'sum_insured_mwk': float(pol.sum_insured_mwk),
                        'premium_mwk': float(pol.premium_mwk),
                        'trigger_days': int(pol.trigger_dry_spell_days),
                        'observed_days': obs_days,
                        'status': pol.get_status_display(),
                        'raw_status': pol.status,
                        'provider': pol.mobile_money_provider,
                        'payout_mwk': float(pol.payout_mwk or 0),
                        'station_source': src_name,
                    }
            except Exception:
                pass

            # Real Satellite Parcel & Latest Observation
            try:
                parcel = SatelliteParcel.objects.filter(farm=self.farm).first()
                if parcel:
                    latest_obs = SatelliteObservation.objects.filter(parcel=parcel).order_by('-observed_date').first()
                    ctx['satellite'] = {
                        'parcel_name': parcel.name,
                        'area_ha': float(parcel.calculated_area_ha),
                        'ndvi': float(latest_obs.mean_ndvi if latest_obs else parcel.mean_ndvi),
                        'moisture_pct': float((latest_obs.soil_moisture_pct if latest_obs and latest_obs.soil_moisture_pct is not None else parcel.soil_moisture_pct)),
                        'stress_level': parcel.get_stress_level_display(),
                        'observed_date': str(latest_obs.observed_date if latest_obs else parcel.last_satellite_pass),
                    }
            except Exception:
                pass

        if not dist_obj:
            dist_obj = District.objects.filter(name__icontains=ctx['district']).first() or District.objects.first()
            if dist_obj:
                ctx['district'] = dist_obj.name
                ctx['district_slug'] = dist_obj.slug

        # Connected WeatherStation 10-year analysis & 14-day forecast
        if dist_obj:
            try:
                station = WeatherStation.objects.filter(district=dist_obj, is_active=True).first()
                forecasts = list(WeatherForecast.objects.filter(station=station).order_by('target_date')[:14]) if station else []
                if forecasts:
                    ctx['forecast_risk'] = analyze_forecast_dry_spells(forecasts)
                    ctx['recent_weather'] = {
                        'station_name': station.name,
                        'rain_14d_mm': float(ctx['forecast_risk']['total_rain_mm']),
                        'max_dry_streak': int(ctx['forecast_risk']['max_dry_streak']),
                        'advisory': ctx['forecast_risk']['advisory'],
                    }
                outlook = analyze_10yr_and_predict(dist_obj, station, forecasts)
                if outlook and outlook.get('has_data'):
                    ctx['climate_outlook'] = outlook
            except Exception:
                pass

        # Unified benchmark fallback break-evens for core crops missing from active plan
        try:
            for slug in ('maize', 'groundnuts', 'soybeans', 'common-beans', 'cassava', 'rice', 'sorghum', 'tobacco'):
                if slug not in ctx['break_evens']:
                    crop_obj = Crop.objects.filter(slug=slug).first()
                    if crop_obj:
                        bm = get_crop_benchmarks(crop_obj, farm=self.farm, district_slug=ctx['district_slug'], climate_outlook=ctx['climate_outlook'])
                        ctx['break_evens'][slug] = {
                            'crop': crop_obj.name,
                            'area': ctx['land_ha'],
                            'be_price': float(bm['break_even_price_mwk']),
                            'est_margin': float((bm['yield_kg_ha'] * bm['price_kg_mwk'] - bm['cost_ha_mwk']) * Decimal(str(ctx['land_ha']))),
                            'est_yield': float(bm['yield_kg_ha'] * Decimal(str(ctx['land_ha']))),
                            'source': f"{bm['cost_source']} / {bm['yield_source']}",
                        }
        except Exception:
            pass

        # Live Fertilizer / Input Benchmarks for maize (or first preferred crop)
        try:
            maize_crop = Crop.objects.filter(slug='maize').first()
            if maize_crop:
                bm_qs = InputCostBenchmark.objects.filter(crop=maize_crop).order_by('-season_year')
                bm_year = bm_qs.first().season_year if bm_qs.exists() else None
                if bm_year:
                    for row in bm_qs.filter(season_year=bm_year):
                        ctx['input_prices'][row.input_category] = float(row.benchmark_price_mwk_per_ha)
                    ctx['input_prices']['year'] = bm_year
                if self.farm:
                    ov = SeasonalInputCost.objects.filter(farm=self.farm, crop=maize_crop).order_by('-season_year').first()
                    if ov:
                        for cat, fld in (('seed', 'seed_cost_mwk_per_ha'), ('basal_fert', 'basal_fert_cost_mwk_per_ha'), ('top_dress', 'top_dress_cost_mwk_per_ha')):
                            val = getattr(ov, fld, None)
                            if val is not None:
                                ctx['input_prices'][cat] = float(val)
        except Exception:
            pass

        # Live DailyMarketPrice (farm district hub first, then national), plus CropPrice fallback
        try:
            dmp_qs = DailyMarketPrice.objects.select_related('crop', 'hub', 'hub__district').order_by('-date')
            local_prices = list(dmp_qs.filter(hub__district=dist_obj)[:30]) if dist_obj else []
            for dmp in local_prices + list(dmp_qs[:40]):
                slug = dmp.crop.slug
                if slug not in ctx['market_prices']:
                    val = dmp.price_wholesale_mwk or dmp.price_farmgate_mwk or dmp.price_retail_mwk or Decimal('0.00')
                    m_type = 'Wholesale' if dmp.price_wholesale_mwk else ('Farmgate' if dmp.price_farmgate_mwk else 'Retail')
                    ctx['market_prices'][slug] = {
                        'name': dmp.crop.name,
                        'price': float(val),
                        'farmgate': float(dmp.price_farmgate_mwk) if dmp.price_farmgate_mwk else None,
                        'wholesale': float(dmp.price_wholesale_mwk) if dmp.price_wholesale_mwk else None,
                        'trend': dmp.price_trend,
                        'market_type': m_type,
                        'hub': dmp.hub.name,
                    }

            # Live spatial arbitrage for maize (local hub vs highest wholesale hub)
            local_maize = DailyMarketPrice.objects.select_related('hub').filter(
                crop__slug='maize', hub__district=dist_obj
            ).order_by('-date').first() if dist_obj else None
            best_maize = DailyMarketPrice.objects.select_related('hub').filter(
                crop__slug='maize', price_wholesale_mwk__isnull=False
            ).order_by('-price_wholesale_mwk', '-date').first()
            if local_maize and best_maize and local_maize.hub_id != best_maize.hub_id:
                local_px = float(local_maize.price_farmgate_mwk or local_maize.price_wholesale_mwk or 0)
                dest_px = float(best_maize.price_wholesale_mwk or 0)
                tc = TransportCost.objects.filter(
                    from_location__icontains=local_maize.hub.name.split()[0]
                ).first() or TransportCost.objects.first()
                freight_per_kg = float(tc.cost_per_50kg_bag_mwk) / 50.0 if tc else 40.0
                if dest_px > local_px > 0:
                    ctx['arbitrage'] = {
                        'local_hub': local_maize.hub.name,
                        'local_price': round(local_px, 0),
                        'dest_hub': best_maize.hub.name,
                        'dest_price': round(dest_px, 0),
                        'gross_spread': round(dest_px - local_px, 0),
                        'freight_per_kg': round(freight_per_kg, 0),
                        'net_gain': round((dest_px - local_px) - freight_per_kg, 0),
                    }
        except Exception:
            pass

        try:
            for cp in CropPrice.objects.select_related('crop').order_by('-year', '-month')[:24]:
                slug = getattr(cp.crop, 'slug', str(cp.crop_id))
                if slug not in ctx['market_prices']:
                    price_val = (
                        getattr(cp, 'price_wholesale_mwk', None)
                        or getattr(cp, 'price_farmgate_mwk', None)
                        or getattr(cp, 'price_retail_mwk', None)
                        or Decimal('0.00')
                    )
                    market_type = 'Wholesale' if getattr(cp, 'price_wholesale_mwk', None) else ('Farmgate' if getattr(cp, 'price_farmgate_mwk', None) else 'Retail')
                    ctx['market_prices'][slug] = {
                        'name': cp.crop.name,
                        'price': float(price_val),
                        'farmgate': float(cp.price_farmgate_mwk) if cp.price_farmgate_mwk else None,
                        'wholesale': float(cp.price_wholesale_mwk) if cp.price_wholesale_mwk else None,
                        'trend': 'stable',
                        'market_type': market_type,
                    }
        except Exception:
            pass

        return ctx

    # ── Routing & Language Detection ──────────────────────────────────────────

    def _detect_language(self, msg: str, force_lang: str) -> str:
        if force_lang in ('en', 'english'):
            return 'en'
        if force_lang in ('ch', 'chichewa'):
            return 'ch'
        if force_lang in ('tum', 'tumbuka'):
            return 'tum'

        tumbuka_markers = [
            'kasi', 'wuli', 'ntchaku', 'ndingapanga', 'ngoma', 'syaba', 'mayawu',
            'yewo', 'muli wuli', 'ndalama zane', 'chakurya', 'vuma', 'kuŵa', 'kuwa',
            'pajumba', 'phindu lane', 'nkhani ya', 'munda wane', 'mvula ya', 'tithire',
            'nitole', 'niguliske', 'kuti ni', 'chiswe chiku', 'ni chichi', 'chichi',
            'monile', 'muhanya uno',
        ]
        if any(m in msg for m in tumbuka_markers):
            return 'tum'

        chichewa_markers = [
            'ndidzale', 'kodi', 'liti', 'mvula', 'chimanga', 'mtedza', 'fetereza',
            'munda', 'chifukwa', 'wanji', 'bwanji', 'mbozi', 'nthaka', 'manyowa',
            'kukolola', 'kugulitsa', 'ndalama', 'phindu', 'moni', 'zikomo', 'yacedwa',
            'yachedwa', 'ndigulitse', 'nsikiti', 'kusunga', 'inshuwaransi',
            'ndifotokozere', 'mpira', 'nyimbo', 'nkhuku', 'mbuzi', 'nkhumba', 'nsomba',
            'matimati', 'anyenzi', 'kabichi', 'chinangwa', 'mpunga', 'nyemba',
            'fodya', 'ndani', 'chonde', 'ndithandize', 'ulimi', 'chiyani', 'ndi chiyani',
        ]
        if any(m in msg for m in chichewa_markers):
            return 'ch'

        return 'en'

    def _detect_crop_slug(self, msg: str) -> str:
        for slug, aliases in CROP_ALIASES.items():
            for a in aliases:
                if re.search(r'\b' + re.escape(a) + r'\b', msg):
                    return slug
        return 'maize'

    def _extract_offer_price(self, msg: str):
        """Extract a MWK/kg offer price while ignoring bag sizes, hectares, or durations."""
        patterns = [
            r'(?:mwk|mk|k)\s*(\d[\d,]*(?:\.\d+)?)',
            r'(\d[\d,]*(?:\.\d+)?)\s*(?:mwk|kwacha|/\s*kg|per\s*kg)',
            r'(?:price|offer|bid|mtengo)\s*(?:of|is|wa)?\s*(\d[\d,]*(?:\.\d+)?)',
        ]
        for pat in patterns:
            m = re.search(pat, msg)
            if m:
                val = float(m.group(1).replace(',', ''))
                if 1 <= val <= 50000:
                    return val
        for m in re.finditer(r'\b(\d[\d,]*(?:\.\d+)?)\b', msg):
            after = msg[m.end():m.end() + 10]
            if re.match(r'\s*(?:ha|hectare|acre|day|days|week|weeks|month|year|bag|bags|%|mm)', after):
                continue
            val = float(m.group(1).replace(',', ''))
            if 10 <= val <= 20000:
                return val
        return None

    def _extract_area_ha(self, msg: str):
        """Parse hectares or acres from a user question; defaults to active farm land if omitted."""
        m = re.search(r'(\d+(?:\.\d+)?)\s*(ha|hectare|hectares|acre|acres|eka|maeka)\b', msg)
        if m:
            qty = float(m.group(1))
            unit = m.group(2)
            if unit in ('acre', 'acres', 'eka', 'maeka'):
                return round(qty * 0.4047, 2), f"{qty:g} acre(s)"
            return round(qty, 2), f"{qty:g} ha"
        return self.context['land_ha'], f"{self.context['land_ha']:g} ha (active farm)"

    def _handle_off_topic(self, lang: str) -> dict:
        if lang == 'ch':
            reply = (
                "**Pepani — ndine mlangizi wa ULIMI okha!**\n\n"
                "Ine **Mlimi AI** ndimayankha mafunso okhudza **ulimi, mbewu, ziweto, nthaka, nyengo, fetereza, tizirombo, misika, ndi bizinesi ya ulimi** okha.\n\n"
                "Yesani kundifunsa monga:\n"
                "- *Ndidzale liti chimanga ngati mvula yachedwa?*\n"
                "- *Ndigulitse kuti chimanga kapena ndisunge m'matumba a PICS?*\n"
                "- *Kodi nkhuku zanga ndiziteteze bwanji ku Newcastle disease?*"
            )
            audio = "Pepani, ine ndine mlangizi wa ulimi okha. Chonde funsani mafunso okhudza mbewu, ziweto, nthaka, nyengo, kapena misika."
        elif lang == 'tum':
            reply = (
                "**Pepani — ndine mulongozgi wa ULIMI pera!**\n\n"
                "Ine **Mlimi AI** nkhuzgora mafunso gha **ulimi, mbuto, viweto, dongo, nyengo, feteleza, vibombo, na misika** pera.\n\n"
                "Funsani nga ni:\n"
                "- *Kasi ningapanda pawuli ngoma usange mvula yachedwa?*\n"
                "- *Kasi mtengo wa MWK 750/kg pa ngoma uli na phindu?*\n"
                "- *Kasi ningavikilira wuli nkhuku ku Newcastle disease?*"
            )
            audio = "Pepani, ndine mulongozgi wa ulimi pera. Funsani vya mbuto, viweto, dongo, nyengo, panji misika."
        else:
            reply = (
                "**Agriculture Only — Please Ask a Farming Question**\n\n"
                "I'm **Mlimi AI**, your dedicated agricultural assistant. I only answer questions about **crops, soils, fertilizers, pests & diseases, weather, irrigation, livestock, poultry, fish/bees, post-harvest storage, markets, and agribusiness**.\n\n"
                "Try asking me:\n"
                "- *\"How many bags of NPK and Urea do I need for 2 acres of maize?\"*\n"
                "- *\"Why are my lower maize leaves turning yellow after heavy rain?\"*\n"
                "- *\"How do I prevent late blight in tomatoes or Newcastle disease in chickens?\"*"
            )
            audio = "I am Mlimi AI, focused only on agriculture. Please ask a question about crops, livestock, soils, weather, storage, or markets."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'off_topic',
            'engine_mode': 'verified_engine',
            'lang': lang,
            'context_used': ['Scope Guardrail: Agriculture Only'],
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_input_calculator(self, msg: str, lang: str) -> dict:
        crop_slug = self._detect_crop_slug(msg)
        area_ha, area_lbl = self._extract_area_ha(msg)
        rates = {
            'maize': {'name': 'Maize', 'seed_kg_ha': 25, 'npk_kg_ha': 100, 'urea_kg_ha': 100, 'spacing': '75 cm rows × 25 cm (1 seed) or 75 cm (3 seeds)'},
            'groundnuts': {'name': 'Groundnuts', 'seed_kg_ha': 80, 'npk_kg_ha': 0, 'urea_kg_ha': 0, 'spacing': '75 cm × 10–15 cm (1 seed)'},
            'soybeans': {'name': 'Soybeans', 'seed_kg_ha': 60, 'npk_kg_ha': 0, 'urea_kg_ha': 0, 'spacing': '45 cm × 5–10 cm (inoculate seed!)'},
            'common-beans': {'name': 'Common Beans', 'seed_kg_ha': 60, 'npk_kg_ha': 0, 'urea_kg_ha': 0, 'spacing': '45–50 cm × 10 cm'},
            'rice': {'name': 'Rice', 'seed_kg_ha': 50, 'npk_kg_ha': 100, 'urea_kg_ha': 100, 'spacing': '20 × 20 cm transplanted'},
            'sorghum': {'name': 'Sorghum', 'seed_kg_ha': 10, 'npk_kg_ha': 50, 'urea_kg_ha': 50, 'spacing': '75 cm × 25 cm'},
            'cassava': {'name': 'Cassava', 'seed_kg_ha': 0, 'npk_kg_ha': 0, 'urea_kg_ha': 0, 'spacing': '90 × 90 cm (20–25 cm stem cuttings)'},
            'tobacco': {'name': 'Tobacco', 'seed_kg_ha': 0, 'npk_kg_ha': 200, 'urea_kg_ha': 100, 'spacing': '105–120 cm × 55–60 cm'},
        }
        r = rates.get(crop_slug, rates['maize'])
        seed_kg = round(r['seed_kg_ha'] * area_ha, 1)
        npk_bags = round((r['npk_kg_ha'] * area_ha) / 50.0, 1)
        urea_bags = round((r['urea_kg_ha'] * area_ha) / 50.0, 1)

        ip = self.context.get('input_prices') or {}
        cost_parts = []
        est_total = 0.0
        for cat, lbl in (('seed', 'Seed'), ('basal_fert', 'Basal NPK'), ('top_dress', 'Top-Dress Urea')):
            if crop_slug == 'maize' and ip.get(cat):
                val = ip[cat] * area_ha
                est_total += val
                cost_parts.append(f"{lbl}: MWK {val:,.0f}")
        cost_line = f"\n- **Estimated Input Cost (from FarmPulse Ledger):** **MWK {est_total:,.0f}** ({', '.join(cost_parts)})" if est_total > 0 else ""

        if lang == 'ch':
            reply = (
                f"**Kuwerengera Mbewu ndi Fetereza — {r['name']} pa {area_lbl} ({area_ha} ha):**\n\n"
                f"- **Mbewu**: **{seed_kg} kg** *(ngati ndi chinangwa/fodya: mbeŵu kapena zisonga)*\n"
                f"- **NPK (Basal 50kg bags)**: **{npk_bags} matumba**\n"
                f"- **Urea (Top-Dress 50kg bags)**: **{urea_bags} matumba**\n"
                f"- **Mtunda (Spacing)**: {r['spacing']}{cost_line}"
            )
            audio = f"Pa {r['name']} pa {area_lbl}, mukufuna mbewu makilogramu {seed_kg:.0f}, matumba {npk_bags} a NPK ndi matumba {urea_bags} a Urea."
        elif lang == 'tum':
            reply = (
                f"**Kuŵelengera Mbuto na Feteleza — {r['name']} pa {area_lbl} ({area_ha} ha):**\n\n"
                f"- **Mbuto**: **{seed_kg} kg**\n"
                f"- **NPK (50kg bags)**: **{npk_bags} matumba**\n"
                f"- **Urea (50kg bags)**: **{urea_bags} matumba**\n"
                f"- **Spacing**: {r['spacing']}{cost_line}"
            )
            audio = f"Pa {r['name']} pa {area_lbl}, mukhumbika mbuto {seed_kg:.0f} kg, NPK {npk_bags} bags, na Urea {urea_bags} bags."
        else:
            reply = (
                f"**Verified Input Calculator — {r['name']} ({area_lbl} / {area_ha} ha):**\n\n"
                f"- **Certified Seed**: **{seed_kg} kg** ({r['spacing']})\n"
                f"- **Basal NPK (50 kg bags)**: **{npk_bags} bag(s)**\n"
                f"- **Top-Dress Urea (50 kg bags)**: **{urea_bags} bag(s)**{cost_line}\n\n"
                f"*Tip: Split Urea 50/50 at week 3 and week 6 right before expected rain.*"
            )
            audio = f"For {area_lbl} of {r['name']}, you need {seed_kg:.0f} kilograms of seed, {npk_bags} bags of NPK, and {urea_bags} bags of Urea."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'input_calculator',
            'context_used': [f"Area: {area_ha} ha", f"Crop: {r['name']}", "DARS Standard Application Rate"],
            'suggested_followups': self._default_followups(lang),
        }

    def process_query(self, user_message: str, force_lang: str = None) -> dict:
        msg = user_message.lower().strip()
        lang = self._detect_language(msg, force_lang)

        # 1. Warm greetings / capability questions
        if is_greeting_or_meta(msg):
            res = self._handle_general_farm_advisory(msg, lang)
            res.setdefault('engine_mode', 'verified_engine')
            res.setdefault('lang', lang)
            return res

        # 2. Strict Agriculture-Only Guardrail (block clearly off-topic queries first!)
        if is_clearly_non_agri(msg):
            return self._handle_off_topic(lang)

        in_agri_thread = bool(self.history) and is_short_followup(msg)
        has_agri = has_agri_signal(msg)

        # 3. Exact verified math/telemetry handlers (always mathematically exact!)
        if any(w in msg for w in ['how many bags', 'how much seed', 'how much fertilizer', 'calculate fertilizer', 'bag of urea', 'bags of npk', 'bags of urea', 'seed rate', 'spacing for', 'matumba angati']):
            res = self._handle_input_calculator(msg, lang)
            res.setdefault('engine_mode', 'verified_engine')
            res.setdefault('lang', lang)
            return res
        if any(w in msg for w in ['ndvi', 'satellite', 'sentinel', 'canopy', 'vra', 'variable rate', 'drone', 'field twin', 'setilayiti']):
            res = self._handle_satellite_and_vra(msg, lang)
            res.setdefault('engine_mode', 'verified_engine')
            res.setdefault('lang', lang)
            return res
        if any(w in msg for w in ['break-even', 'breakeven', 'phindu', 'wopindulitsa', 'profitable', 'cost per kg', 'selling price', 'offer', 'bid', 'niguliske']) and self._extract_offer_price(msg) is not None:
            res = self._handle_break_even_and_pricing(msg, lang)
            res.setdefault('engine_mode', 'verified_engine')
            res.setdefault('lang', lang)
            return res
        if any(w in msg for w in ['insurance', 'inshuwaransi', 'policy', 'trigger', 'payout', 'airtel money', 'mpamba']):
            res = self._handle_insurance_queries(msg, lang)
            res.setdefault('engine_mode', 'verified_engine')
            res.setdefault('lang', lang)
            return res

        # 4. If GEMINI_API_KEY is configured, let the real LLM brain reason over ANY agricultural or ambiguous query
        #    (with strict [OFF_TOPIC] guardrail + full live telemetry + 10-turn memory!)
        if getattr(settings, 'GEMINI_API_KEY', ''):
            hybrid = self._try_gemini_hybrid(user_message, lang)
            if hybrid:
                return hybrid

        # 5. Deterministic Offline Guardrail: reject non-agricultural queries with zero ag signal
        if not has_agri and not in_agri_thread:
            return self._handle_off_topic(lang)

        # 6. Match specialist offline knowledge base FIRST so definition questions like
        #    "what is agriculture?" or "what is crop rotation?" get direct, clean answers!
        kb_match = match_knowledge_entry(msg)
        if kb_match and (
            kb_match.get('category') == 'ag_fundamentals'
            or not any(w in msg for w in ['break-even', 'breakeven', 'msika', 'market', 'arbitrage', 'pics', 'store', 'storage'])
        ):
            localized = kb_match.get('reply_ch') if lang == 'ch' else (kb_match.get('reply_tum') if lang == 'tum' else None)
            body = localized or kb_match['reply']
            plain_audio = re.sub(r'[*_`#>\-]+', ' ', body)
            plain_audio = re.sub(r'\s+', ' ', plain_audio).strip()[:360]
            ctx_used = [kb_match['source']] if kb_match.get('source') else []
            res = {
                'reply': body,
                'audio_text': plain_audio,
                'category': kb_match['category'],
                'context_used': ctx_used,
                'suggested_followups': [],
            }
        elif any(w in msg for w in ['store', 'storage', 'pics', 'hermetic', 'weevil', 'sell now', 'kusunga', 'matumba', 'kafadzi', 'nkhokwe']):
            res = self._handle_storage_and_timing(msg, lang)
        elif any(w in msg for w in ['break-even', 'breakeven', 'phindu', 'wopindulitsa', 'profitable', 'cost per kg', 'selling price', 'offer', 'bid', 'niguliske']):
            res = self._handle_break_even_and_pricing(msg, lang)
        elif any(w in msg for w in ['msika', 'market', 'mitundu', 'lunzu', 'limbe', 'mchesi', 'jenda', 'arbitrage', 'kugulitsa', 'transport', 'where to sell', 'kuti ni']):
            res = self._handle_market_arbitrage(msg, lang)
        elif any(w in msg for w in ['liti', 'delayed', 'mvula yachedwa', 'mvula yacedwa', 'late rain', 'kudzalidwa', 'planting date', 'when to plant', 'dry spell', 'kasi mvula', 'kupanda', 'ningapanda', 'pawuli', 'tipande']):
            res = self._handle_planting_dates(msg, lang)
        elif any(w in msg for w in ['fetereza', 'urea', 'npk', 'fertilizer', 'basal', 'can ', 'manyowa', 'd-compound', 'fertiliser', 'ph ', 'acidity', 'lime', 'feteleza']):
            res = self._handle_fertilizer_management(msg, lang)
        elif any(w in msg for w in ['mbozi', 'armyworm', 'fall armyworm', 'tizirombo', 'pest', 'disease', 'chiswe', 'chambwe', 'aphid', 'neem', 'vibombo']):
            res = self._handle_pest_defense(msg, lang)
        elif any(w in msg for w in ['kusakaniza', 'intercropping', 'mtedza', 'soya', 'groundnut', 'bean', 'legume', 'nitrogen', 'syaba']):
            res = self._handle_crop_selection_and_intercrop(msg, lang)
        elif any(w in msg for w in ['chinyezi', 'moisture', 'mulching', 'tied ridge', 'madzi', 'chilala', 'drought', 'majinji']):
            res = self._handle_soil_and_moisture(msg, lang)
        else:
            res = self._handle_unknown_agri_query(user_message, lang)

        res.setdefault('engine_mode', 'verified_engine')
        res.setdefault('lang', lang)
        return res

    # ── Optional Grounded Gemini API Hybrid Layer ─────────────────────────────

    def _try_gemini_hybrid(self, user_message: str, lang: str):
        api_key = getattr(settings, 'GEMINI_API_KEY', '') or ''
        if not api_key:
            return None
        model = getattr(settings, 'GEMINI_MODEL', 'gemini-3.5-flash-lite') or 'gemini-3.5-flash-lite'
        lang_name = {'ch': 'Chichewa', 'tum': 'Tumbuka', 'en': 'English'}.get(lang, 'English')

        history_lines = []
        for turn in self.history[-10:]:
            role = 'Farmer' if turn.get('role') == 'user' else 'Mlimi AI'
            history_lines.append(f"{role}: {str(turn.get('content', ''))[:350]}")
        history_block = "\n".join(history_lines) if history_lines else "(new conversation)"

        telemetry_json = json.dumps({
            'farm': self.context['farm_name'],
            'district': self.context['district'],
            'land_ha': self.context['land_ha'],
            'soil': self.context['soil'],
            'soil_ph': self.context['soil_ph'],
            'irrigation': self.context['irrigation'],
            'active_plan': self.context['active_plan'],
            'break_evens_mwk_per_kg': {k: round(v['be_price'], 2) for k, v in list(self.context['break_evens'].items())[:8]},
            'input_prices': self.context['input_prices'],
            'market_prices': self.context['market_prices'],
            'arbitrage': self.context['arbitrage'],
            'climate_outlook': {
                k: self.context['climate_outlook'][k]
                for k in ('station_name', 'predicted_annual_mm', 'anomaly_pct', 'dry_spell_prob_pct', 'trend_label')
            } if self.context.get('climate_outlook') else None,
            'forecast_14d': self.context['recent_weather'],
            'insurance': self.context['insurance'],
            'satellite': self.context['satellite'],
            'journey': self.context['active_journey'],
        }, default=str)

        system_prompt = (
            f"You are Mlimi AI, a brilliant, warm, practical agricultural intelligence assistant for Malawi (aligned with Chitedze/DARS & DAHLD guidance).\n"
            f"STRICT DOMAIN RULE:\n"
            f"- Answer ONLY questions related to agriculture, farming, crops, horticulture, soils, fertilizers, pests/diseases, weather/climate, irrigation, livestock, poultry, aquaculture, beekeeping, post-harvest storage, agribusiness, farm finance, or markets.\n"
            f"- If the user asks about ANYTHING non-agricultural (sports, coding, movies, music, politics, dating, jokes, crypto, general trivia, etc.), start your reply EXACTLY with `[OFF_TOPIC]` followed by a polite 1-2 sentence message in {lang_name} asking them to ask agricultural questions instead.\n"
            f"RESPONSE RULES:\n"
            f"- Answer naturally, concisely, clearly, and intelligently in {lang_name} using clean markdown (like Gemini).\n"
            f"- ONLY mention the user's farm size, soil, district, weather, satellite, or insurance data when directly relevant to their question. Never dump farm telemetry in general definitions or unrelated questions.\n"
            f"- Ground farm-specific numbers ONLY in this live FarmPulse telemetry JSON (never fabricate local prices, policies, or unsafe pesticide doses):\n"
            f"{telemetry_json}\n"
            f"Recent conversation (use for follow-up continuity):\n{history_block}"
        )

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            resp = requests.post(
                url,
                headers={'x-goog-api-key': api_key, 'Content-Type': 'application/json'},
                json={
                    'system_instruction': {'parts': [{'text': system_prompt}]},
                    'contents': [{'role': 'user', 'parts': [{'text': user_message}]}],
                    'generationConfig': {'temperature': 0.35, 'maxOutputTokens': 700},
                },
                timeout=15,
            )
            if resp.status_code != 200:
                logger.warning("Gemini hybrid returned %s; falling back to local engine.", resp.status_code)
                return None
            payload = resp.json()
            reply_text = payload['candidates'][0]['content']['parts'][0]['text'].strip()
            if not reply_text:
                return None
            is_off_topic = reply_text.startswith('[OFF_TOPIC]')
            if is_off_topic:
                reply_text = reply_text.replace('[OFF_TOPIC]', '', 1).strip()
            plain_audio = re.sub(r'[*_`#>\-]+', ' ', reply_text)
            plain_audio = re.sub(r'\s+', ' ', plain_audio).strip()[:450]
            return {
                'reply': reply_text,
                'audio_text': plain_audio,
                'category': 'off_topic' if is_off_topic else 'hybrid_advisory',
                'engine_mode': 'gemini_hybrid',
                'lang': lang,
                'context_used': [],
                'suggested_followups': [],
            }
        except Exception as exc:
            logger.warning("Gemini hybrid call skipped (%s); using verified local engine.", exc)
            return None

    def _default_followups(self, lang: str):
        if lang == 'ch':
            return [
                "Ndidzale liti chimanga ngati mvula yachedwa?",
                "Kodi mtengo wa MWK 750/kg pa chimanga ndi wopindulitsa?",
                "Ndisunge mbewu m'matumba a PICS kapena ndigulitse tsopano?",
            ]
        if lang == 'tum':
            return [
                "Kasi ningapanda pawuli ngoma usange mvula yachedwa?",
                "Kasi mtengo wa MWK 750/kg pa ngoma uli na phindu?",
                "Kasi inshuwaransi yane yili wuli?",
            ]
        return [
            "When should I plant maize if rains are delayed?",
            "Is an offered price of MWK 750/kg profitable for maize?",
            "Should I store maize in PICS bags or sell now?",
        ]

    # ── Domain Handlers (EN / CH / TUM) ───────────────────────────────────────

    def _handle_planting_dates(self, msg: str, lang: str) -> dict:
        district = self.context['district']
        outlook = self.context.get('climate_outlook')
        rw = self.context.get('recent_weather')
        ctx_tags = [f"Farm Land: {self.context['land_ha']} ha", "Chitedze Variety Handbook"]
        live_en = live_ch = live_tum = ""

        if outlook:
            live_en = (
                f"\n\n**Live Station Outlook ({outlook['station_name']}, {outlook['years_start']}–{outlook['years_end']}):** "
                f"Predicted rainfall **{outlook['predicted_annual_mm']:.0f} mm** ({outlook['anomaly_pct']:+.1f}% vs 10-yr normal), "
                f"Jan/Feb dry-spell risk **{outlook['dry_spell_prob_pct']}%**."
            )
            live_ch = (
                f"\n\n**Zonenedwa za Station ({outlook['station_name']}, {outlook['years_start']}–{outlook['years_end']}):** "
                f"Mvula yodziwikiratu **{outlook['predicted_annual_mm']:.0f} mm** ({outlook['anomaly_pct']:+.1f}%), "
                f"chiopsezo cha chilala Jan/Feb **{outlook['dry_spell_prob_pct']}%**."
            )
            live_tum = (
                f"\n\n**Zya pa Station ({outlook['station_name']}, {outlook['years_start']}–{outlook['years_end']}):** "
                f"Mvula yikuyembekezeka **{outlook['predicted_annual_mm']:.0f} mm** ({outlook['anomaly_pct']:+.1f}%), "
                f"kuyophya kwa chilala Jan/Feb **{outlook['dry_spell_prob_pct']}%**."
            )
            ctx_tags.insert(0, f"10-Yr Archive: {outlook['station_name']}")

        if rw:
            live_en += f" Next 14 days: **{rw['rain_14d_mm']:.1f} mm** forecast ({rw['max_dry_streak']} max dry days)."
            live_ch += f" Masiku 14 akubwerawa: **{rw['rain_14d_mm']:.1f} mm** ({rw['max_dry_streak']} masiku opanda mvula)."
            live_tum += f" Mazuŵa 14 ghakwiza: **{rw['rain_14d_mm']:.1f} mm** ({rw['max_dry_streak']} mazuŵa ghalije mvula)."
            ctx_tags.insert(0, f"14-Day Forecast: {rw['rain_14d_mm']:.0f}mm")
        if not outlook and not rw:
            ctx_tags.insert(0, f"DCCMS {district} Station")

        if lang == 'ch':
            reply = (
                f"**Malangizo pa Nthawi Yodzala ku {district}:**{live_ch}\n\n"
                f"1. **Mlingo wa Mvula Yoyamba**: Osadzala mbewu mpaka mvula itafika 25–30 mm m'maola 24–48 (nthaka yonyowa 15–20 cm).\n"
                f"2. **Ngati Mvula Yachedwa**: Sankhani mitundu yotenga masiku 90–110:\n"
                f"   - **Chimanga**: SC 403, SC 537, kapena Kanyani.\n"
                f"   - **Mtedza**: CG7 kapena Baka (masiku 100).\n"
                f"   - **Nyemba**: Maluwa kapena Nanyati (masiku 75).\n"
                f"3. **Kusunga Chinyezi**: Konzekerani maenje a Sasakawa kapena tied ridging kuti nthaka isunge madzi."
            )
            audio = f"Malangizo a nthawi yodzala ku {district}. Dikirani mvula yoposa 25mm musanadzale. Ngati yachedwa, gwiritsani ntchito mbewu zachangu monga SC 403 ndi mtedza wa CG7."
        elif lang == 'tum':
            reply = (
                f"**Ulongozgi wa Nyengo ya Kupanda ku {district}:**{live_tum}\n\n"
                f"1. **Mvula Yakwamba**: Mungapandanga yayi m'paka mvula yafika 25–30 mm mu mazuŵa 1–2 (dongo linyowe 15–20 cm).\n"
                f"2. **Usange Mvula Yachedwa**: Sankhani mbuto izo zikukura mwaluŵiro (mazuŵa 90–110):\n"
                f"   - **Ngoma (Maize)**: SC 403, SC 537, panji DKC 80-33.\n"
                f"   - **Syaba (Groundnuts)**: CG7 panji Baka.\n"
                f"   - **Nyemba**: Maluwa panji Nanyati.\n"
                f"3. **Kusunga Majinji**: Pangani mizere yakujalira majinji (tied ridges) kuti majinji ghasungike."
            )
            audio = f"Ulongozgi wa kupanda ku {district}. Lindilirani mvula ya 25mm pambere mundapande. Usange mvula yachedwa, pandani SC 403 na syaba za CG7."
        else:
            reply = (
                f"**Planting Date & Rainfall Trigger Guidelines for {district}:**{live_en}\n\n"
                f"1. **Effective Planting Trigger**: Wait for at least **25–30 mm** cumulative rainfall within 24–48 hours, wetting soil to 15–20 cm.\n"
                f"2. **Delayed Season Adaptation**: Switch from late-maturing varieties to 90–110 day hybrids:\n"
                f"   - **Hybrid Maize**: SC 403, SC 537, or DKC 80-33.\n"
                f"   - **Groundnuts**: CG7 or Baka (drought-tolerant).\n"
                f"   - **Common Beans**: Fast-maturing dwarf lines (75 days).\n"
                f"3. **Moisture Conservation**: Add tied ridging every 2–3 metres to capture rainfall and cushion mid-season dry spells."
            )
            audio = f"Planting guidance for {district}. Wait for 25 to 30 millimeters of rain before planting. If rains arrive late, switch to early-maturing SC 403 maize and CG7 groundnuts."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'planting_dates',
            'context_used': ctx_tags,
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_fertilizer_management(self, msg: str, lang: str) -> dict:
        soil = self.context['soil']
        district = self.context['district']
        ph = self.context['soil_ph']
        ip = self.context.get('input_prices') or {}

        if ip.get('basal_fert') or ip.get('top_dress'):
            basal_lbl = f"MWK {ip.get('basal_fert', 0):,.0f}/ha" if ip.get('basal_fert') else "live benchmark"
            top_lbl = f"MWK {ip.get('top_dress', 0):,.0f}/ha" if ip.get('top_dress') else "live benchmark"
            cost_tag = f"Input Ledger ({ip.get('year', 'Current')}): Basal {basal_lbl}, Top-Dress {top_lbl}"
        else:
            cost_tag = "Chitedze Split-Dose Protocol"

        ph_en = ph_ch = ph_tum = ""
        if ph is not None:
            if ph < 5.5:
                ph_en = f"\n\n**Soil pH Alert (pH {ph:.1f} — Acidic):** Apply agricultural lime (dolomitic lime 1–2 t/ha) before basal NPK; acidic soil locks up phosphorus and wastes fertilizer money."
                ph_ch = f"\n\n**Chenjezo la pH (pH {ph:.1f} — Nthaka ya Acid):** Thirani layimu (1–2 t/ha) musanathire NPK kuti mbewu zizitha kutenga chakudya cha nthaka."
                ph_tum = f"\n\n**Chenjezgo la pH (pH {ph:.1f} — Dongo lakuŵa Acid):** Thirani layimu (1–2 t/ha) pambere mundathire NPK."
            elif ph > 7.5:
                ph_en = f"\n\n**Soil pH Note (pH {ph:.1f} — Alkaline):** Incorporate compost/kraal manure to improve micronutrient availability."
                ph_ch = f"\n\n**Za pH (pH {ph:.1f}):** Thirani manyowa achilengedwe kuti nthaka ikhale yabwino."
                ph_tum = f"\n\n**Za pH (pH {ph:.1f}):** Thirani manyowa gha chilengedwe mu dongo."
            else:
                ph_en = f"\n\n**Soil pH ({ph:.1f} — Optimal):** Within the ideal 5.8–7.0 maize nutrient-uptake band."
                ph_ch = f"\n\n**pH ya Nthaka ({ph:.1f} — Yabwino):** Ili bwino kwambiri pa chimanga."
                ph_tum = f"\n\n**pH ya Dongo ({ph:.1f} — Yiwemi):** Yili makora pa ngoma."

        if lang == 'ch':
            reply = (
                f"**Ndondomeko Yothira Fetereza pa Nthaka ya {soil} ku {district}:**{ph_ch}\n\n"
                f"1. **Basal (NPK 23:21:0 + 4S)**: Thirani podzala kapena masiku 3–7 chimanga chitangomera (Cup No. 5 pa dzenje lililonse).\n"
                f"2. **Top-Dressing Urea (Magawo Awiri)**:\n"
                f"   - **Gawo 1 (Masabata 3)**: 50% chimanga chikafika pa masamba 4–6.\n"
                f"   - **Gawo 2 (Masabata 6)**: 50% ina mvula ikangoyamba kugwa.\n"
                f"3. **Mtedza & Soya**: Osathira Urea! Gwiritsani ntchito *Rhizobium inoculant* kapena Gypsum."
            )
            audio = f"Ndondomeko ya fetereza pa nthaka ya {soil}. Thirani NPK podzala, ndipo gawanitsani Urea pa sabata 3 ndi sabata 6. Musathire Urea pa mtedza kapena soya."
        elif lang == 'tum':
            reply = (
                f"**Ulongozgi wa Feteleza pa Dongo la {soil} ku {district}:**{ph_tum}\n\n"
                f"1. **Basal (NPK 23:21:0 + 4S)**: Thirani pa nyengo ya kupanda panji mazuŵa 3–7 ngoma zikamera.\n"
                f"2. **Urea (Gaŵani kaŵiri)**:\n"
                f"   - **Gaŵo 1 (Masabata 3)**: 50% pa mahamba 4–6.\n"
                f"   - **Gaŵo 2 (Masabata 6)**: 50% yinyake mvula yikangolokwa.\n"
                f"3. **Syaba na Soya**: Mungathiranga Urea yayi! Gwiriskirani ntchito *Rhizobium inoculant*."
            )
            audio = f"Ulongozgi wa feteleza pa dongo la {soil}. Thirani NPK pakupanda, ndipo gaŵani Urea mu masabata 3 na 6."
        else:
            reply = (
                f"**Split Fertilizer Protocol for {soil} in {district}:**{ph_en}\n\n"
                f"1. **Basal (NPK 23:21:0 + 4S)**: Apply at planting or within 7 days (100 kg/ha; one Cup No. 5 measure placed 5 cm beside and below seed).\n"
                f"2. **Split Top-Dressing (Urea 46% N)**:\n"
                f"   - **Split 1 (3 weeks)**: 50% (50 kg/ha) at 4–6 leaves.\n"
                f"   - **Split 2 (6 weeks / knee-high)**: Remaining 50% right before rainfall — avoid dry-spell volatilization.\n"
                f"3. **Legumes**: Skip Urea on groundnuts & soybeans; inoculate with *Bradyrhizobium* instead."
            )
            audio = f"Fertilizer protocol for {soil}. Apply NPK at planting, then split Urea fifty-fifty at three weeks and six weeks before rainfall."

        ctx = [f"Soil: {soil}" + (f" (pH {ph:.1f})" if ph is not None else ""), cost_tag]
        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'fertilizer_timing',
            'context_used': ctx,
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_pest_defense(self, msg: str, lang: str) -> dict:
        if lang == 'ch':
            reply = (
                "**Kuteteza Chimanga ku Mbozi ya Fall Armyworm (FAW):**\n\n"
                "1. **Kuwunika**: Yang'anani m'mphuno mwa chimanga m'mawa kwambiri. Ngati opanda 10% a zomera akuwonongeka, chitapo kanthu.\n"
                "2. **Njira Zachilengedwe**: Thirani phulusa losakaniza ndi mchenga (1:1) m'mphuno, kapena poperani masamba a Neem osilidwa ndi tsabola.\n"
                "3. **Mankhwala a M'sitolo**: Ngati yaposa 10%, tsatirani malangizo a pa paketi ya **Emamectin Benzoate** kapena **Ampligo** ndi AEDO wanu, popera madzulo."
            )
            audio = "Kuteteza chimanga ku mbozi ya Fall Armyworm. Yang'anani m'mphuno m'mawa. Gwiritsani ntchito phulusa ndi mchenga kapena mankhwala a Neem."
        elif lang == 'tum':
            reply = (
                "**Kujivikilira ku Vibombo vya Fall Armyworm (FAW):**\n\n"
                "1. **Kuwona mwaluŵiro**: Laviskani mu mitima ya ngoma mulenji. Usange 10% ya ngoma zikulyeka, yambani kuvikilira.\n"
                "2. **Mankhwala gha chilengedwe**: Thirani vyotya (ash) na mchenga (1:1) panji maji gha mahamba gha Neem.\n"
                "3. **Mankhwala gha ku sitolo**: Funsani AEDO winu pambere mundapopere **Emamectin Benzoate** mise."
            )
            audio = "Kuvikilira ngoma ku Fall Armyworm. Thirani vyotya na mchenga panji Neem mu mtima wa ngoma mulenji."
        else:
            reply = (
                "**Integrated Pest Management (IPM) for Fall Armyworm:**\n\n"
                "1. **Scouting Threshold**: Inspect whorls twice weekly early morning; act when **≥10%** of plants show fresh feeding or frass.\n"
                "2. **Low-Cost Bio-Controls**: Spoon dry wood ash + fine sand (1:1) directly into the whorl, or spray strained Neem leaf extract (1 kg / 10 L water).\n"
                "3. **Targeted Chemical Escalation**: Only above 10% threshold — apply **Emamectin Benzoate** or **Ampligo** following label dosage and PPE guidance (late afternoon 16:30–18:00), directing the nozzle straight into the whorl."
            )
            audio = "Fall Armyworm IPM: scout early morning twice a week. Below severe infestation, apply wood ash and sand or Neem extract directly into the central whorl."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'pest_defense',
            'context_used': ["MoA FAW IPM Directive", "10% Scouting Threshold"],
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_break_even_and_pricing(self, msg: str, lang: str) -> dict:
        crop_slug = self._detect_crop_slug(msg)
        queried_price = self._extract_offer_price(msg)
        bes = self.context.get('break_evens', {})
        entry = bes.get(crop_slug) or bes.get('maize') or {
            'crop': 'Maize',
            'be_price': 220.0,
            'est_yield': 2200.0,
            'source': 'Malawi Baseline Estimate',
        }
        crop_name = entry['crop']
        be_price = float(entry['be_price'])
        est_yield = float(entry.get('est_yield') or 0)
        mkt = self.context.get('market_prices', {}).get(crop_slug)
        mkt_note = f" (Current {mkt['hub'] if mkt.get('hub') else 'market'} ref: MWK {mkt['price']:,.0f}/kg)" if mkt and mkt.get('price') else ""

        verdict = 'benchmark'
        if queried_price is not None and be_price > 0:
            diff = queried_price - be_price
            roi_pct = (diff / be_price) * 100.0
            total_net = diff * est_yield if est_yield > 0 else 0

            if diff < 0:
                verdict = 'loss'
                if lang == 'ch':
                    reply = (
                        f"**CHENJEZO — Mtengo wa MWK {queried_price:,.0f}/kg pa {crop_name} UKUTAYITSA NDALAMA!**\n\n"
                        f"- **Break-Even Yanu ({crop_name})**: MWK {be_price:,.2f}/kg{mkt_note}\n"
                        f"- **Kutayika pa kg**: **MWK {diff:,.2f}/kg** ({roi_pct:.1f}%)\n"
                        f"- **Zomwe mungataye pa zokolola zonse**: pafupifupi **MWK {abs(total_net):,.0f}**\n\n"
                        f"**Chigamulo**: **OSAGULITSA!** Mtengo uwu uli pansi pa ndalama zomwe munawononga. Sungani m'matumba a PICS kapena funsani mitengo ya misika ya wholesale."
                    )
                    audio = f"Chenjezo! Mtengo wa Kwacha {queried_price:.0f} pa {crop_name} ukutayitsa ndalama chifukwa break-even yanu ndi Kwacha {be_price:.0f}. Osagulitsa!"
                elif lang == 'tum':
                    reply = (
                        f"**CHENJEZGO — Mtengo wa MWK {queried_price:,.0f}/kg pa {crop_name} UKUTAYISKA NDALAMA!**\n\n"
                        f"- **Break-Even Yinu**: MWK {be_price:,.2f}/kg{mkt_note}\n"
                        f"- **Kutaya pa kg**: **MWK {diff:,.2f}/kg** ({roi_pct:.1f}%)\n\n"
                        f"**Ulongozgi**: **MUNGAGULISKANGA YAYI!** Sungani mu matumba gha PICS panji wonani misika yinyake."
                    )
                    audio = f"Chenjezgo! Mtengo wa Kwacha {queried_price:.0f} ukutayiska ndalama. Break-even yinu ni Kwacha {be_price:.0f}. Mungaguliskanga yayi!"
                else:
                    reply = (
                        f"**Economic Verdict — LOSS WARNING for MWK {queried_price:,.0f}/kg ({crop_name}):**\n\n"
                        f"- **Your Break-Even Floor ({crop_name})**: **MWK {be_price:,.2f}/kg**{mkt_note}\n"
                        f"- **Net Loss per kg**: **MWK {diff:,.2f}/kg** ({roi_pct:.1f}% below cost)\n"
                        f"- **Estimated Loss Across Harvest ({est_yield:,.0f} kg)**: **-MWK {abs(total_net):,.0f}**\n\n"
                        f"**Verdict**: **DO NOT SELL at this price.** Hold grain in hermetic PICS bags or compare wholesale terminal hubs before committing."
                    )
                    audio = f"Loss warning! An offer of {queried_price:.0f} Kwacha per kilogram for {crop_name} is below your break-even floor of {be_price:.0f} Kwacha. Do not sell."
            elif roi_pct < 15.0:
                verdict = 'marginal'
                if lang == 'ch':
                    reply = (
                        f"**Kusanthula Mtengo wa MWK {queried_price:,.0f}/kg pa {crop_name} — PHINDU LOCHEPETSA:**\n\n"
                        f"- **Break-Even Yanu**: MWK {be_price:,.2f}/kg{mkt_note}\n"
                        f"- **Phindu pa kg**: **+MWK {diff:,.2f}/kg** (+{roi_pct:.1f}%)\n\n"
                        f"**Chigamulo**: Mtengo uwu **ukubweza ndalama zokha ndi phindu lochepa**. Ngati muli ndi PICS bags, yang'anani ngati kusunga kapena kupita ku msika wa wholesale kungapereke phindu labwinoko."
                    )
                    audio = f"Mtengo wa Kwacha {queried_price:.0f} ukubweza ndalama koma phindu lake ndi lochepa ({roi_pct:.0f}%). Onani misika ya wholesale."
                elif lang == 'tum':
                    reply = (
                        f"**Mtengo wa MWK {queried_price:,.0f}/kg pa {crop_name} — PHINDU LICHOKO:**\n\n"
                        f"- **Break-Even Yinu**: MWK {be_price:,.2f}/kg{mkt_note}\n"
                        f"- **Phindu pa kg**: **+MWK {diff:,.2f}/kg** (+{roi_pct:.1f}%)\n\n"
                        f"**Ulongozgi**: Phindu ni lichoko. Wonani usange msika wa wholesale ungapereke mtengo uwemi."
                    )
                    audio = f"Mtengo wa Kwacha {queried_price:.0f} uli na phindu lichoko. Wonani misika yinyake."
                else:
                    reply = (
                        f"**Economic Verdict — MARGINAL OFFER for MWK {queried_price:,.0f}/kg ({crop_name}):**\n\n"
                        f"- **Your Break-Even Floor ({crop_name})**: MWK {be_price:,.2f}/kg{mkt_note}\n"
                        f"- **Net Margin per kg**: **+MWK {diff:,.2f}/kg** (+{roi_pct:.1f}% over cost)\n\n"
                        f"**Verdict**: Covers costs with a thin buffer. Check spatial transport arbitrage or store in PICS bags if you do not urgently need cash."
                    )
                    audio = f"Marginal offer of {queried_price:.0f} Kwacha per kilogram for {crop_name}. It clears your {be_price:.0f} Kwacha break-even by {roi_pct:.0f} percent, so check wholesale hubs before selling."
            else:
                verdict = 'profitable'
                if lang == 'ch':
                    reply = (
                        f"**Kusanthula Mtengo wa MWK {queried_price:,.0f}/kg pa {crop_name} — WOPINDULITSA:**\n\n"
                        f"- **Break-Even Yanu**: MWK {be_price:,.2f}/kg{mkt_note}\n"
                        f"- **Phindu pa kg**: **+MWK {diff:,.2f}/kg** (+{roi_pct:.1f}%)\n"
                        f"- **Phindu lonse pa zokolola**: **+MWK {total_net:,.0f}**\n\n"
                        f"**Chigamulo**: Mtengo wa **MWK {queried_price:,.0f}/kg** ndi **wabwino kwambiri**!"
                    )
                    audio = f"Mtengo wa Kwacha {queried_price:.0f} pa {crop_name} ndi wopindulitsa! Mukupindula Kwacha {diff:.0f} pa kilogalamu."
                elif lang == 'tum':
                    reply = (
                        f"**Mtengo wa MWK {queried_price:,.0f}/kg pa {crop_name} — ULI NA PHINDU!**\n\n"
                        f"- **Break-Even Yinu**: MWK {be_price:,.2f}/kg{mkt_note}\n"
                        f"- **Phindu pa kg**: **+MWK {diff:,.2f}/kg** (+{roi_pct:.1f}%)\n"
                        f"- **Phindu pa zokolola zose**: **+MWK {total_net:,.0f}**\n\n"
                        f"**Chigamulo**: Mtengo uwu uli **makora chomene**!"
                    )
                    audio = f"Mtengo wa Kwacha {queried_price:.0f} pa {crop_name} uli na phindu liwemi chomene."
                else:
                    reply = (
                        f"**Economic Verdict — PROFITABLE BID for MWK {queried_price:,.0f}/kg ({crop_name}):**\n\n"
                        f"- **Your Break-Even Floor ({crop_name})**: MWK {be_price:,.2f}/kg{mkt_note}\n"
                        f"- **Net Profit per kg**: **+MWK {diff:,.2f}/kg** (+{roi_pct:.1f}% above cost)\n"
                        f"- **Projected Net Profit ({est_yield:,.0f} kg)**: **+MWK {total_net:,.0f}**\n\n"
                        f"**Verdict**: **Viable & profitable.** This bid cleanly covers seed, fertilizer, and labour with healthy operating surplus."
                    )
                    audio = f"Profitable offer! {queried_price:.0f} Kwacha per kilogram for {crop_name} beats your {be_price:.0f} Kwacha break-even by {diff:.0f} Kwacha per kilogram."
        else:
            top_crops = list(bes.values())[:5]
            lines = [f"- **{e['crop']}**: MWK {e['be_price']:,.2f}/kg" for e in top_crops]
            table_txt = "\n".join(lines) if lines else f"- **{crop_name}**: MWK {be_price:,.2f}/kg"
            if lang == 'ch':
                reply = f"**Mitengo Yanu Yosapindula (Break-Even) pa {self.context['farm_name']}:**\n\n{table_txt}\n\nOsagulitsa pansi pa mitengo iyi!"
                audio = f"Break-even pa {crop_name} ndi Kwacha {be_price:.0f} pa kilogalamu."
            elif lang == 'tum':
                reply = f"**Mitengo Yinu ya Break-Even pa {self.context['farm_name']}:**\n\n{table_txt}\n\nMungaguliskanga pasi pa mitengo iyi yayi!"
                audio = f"Break-even pa {crop_name} ni Kwacha {be_price:.0f} pa kilogalamu."
            else:
                reply = f"**Economic Verdict — Live Break-Even Floors ({self.context['farm_name']}):**\n\n{table_txt}\n\nNever sell below these floors. Ask e.g. *'Is MWK 350/kg profitable for groundnuts?'* to test a live bid."
                audio = f"Your {crop_name} break-even floor is {be_price:.0f} Kwacha per kilogram."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'break_even_pricing',
            'verdict': verdict,
            'context_used': [entry.get('source', 'Unified Benchmarks'), f"{crop_name} BE Floor: MWK {be_price:,.2f}/kg"],
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_market_arbitrage(self, msg: str, lang: str) -> dict:
        district = self.context['district']
        arb = self.context.get('arbitrage')
        if arb:
            local_hub = arb['local_hub']
            local_px = f"MWK {arb['local_price']:,.0f}/kg"
            dest_hub = arb['dest_hub']
            dest_px = f"MWK {arb['dest_price']:,.0f}/kg"
            gross_sp = f"+MWK {arb['gross_spread']:,.0f}/kg"
            freight_lbl = f"MWK {arb['freight_per_kg']:,.0f}/kg"
            net_lbl = f"{arb['net_gain']:+,.0f}/kg"
            ctx_used = [f"Local Hub: {local_hub} ({local_px})", f"Destination: {dest_hub} ({dest_px})", f"Freight: {freight_lbl}"]
        else:
            local_hub = f"Local Hub ({district})"
            local_px = "MWK 280–300/kg"
            dest_hub = "Limbe / Blantyre"
            dest_px = "MWK 370–395/kg"
            gross_sp = "+MWK 95/kg"
            freight_lbl = "MWK 38–42/kg"
            net_lbl = "+MWK 53–57/kg"
            ctx_used = ["AMIS Wholesale Price Feed", "Corridor Freight Estimate"]

        if lang == 'ch':
            reply = (
                f"**Mwayi wa Malonda (Market Arbitrage — {district}):**\n\n"
                f"1. **{local_hub}**: **{local_px}**\n"
                f"2. **{dest_hub}**: **{dest_px}** ({gross_sp})\n"
                f"3. **Mayendedwe**: ~{freight_lbl} → **Phindu lenileni**: **MWK {net_lbl}**"
            )
            audio = f"Chimanga chili pa {local_px} ku {local_hub}, koma ku {dest_hub} ndi {dest_px}. Mutachotsa mayendedwe, kusiyana ndi Kwacha {net_lbl} pa kilogalamu."
        elif lang == 'tum':
            reply = (
                f"**Misika na Phindu (Market Arbitrage — {district}):**\n\n"
                f"1. **{local_hub}**: **{local_px}**\n"
                f"2. **{dest_hub}**: **{dest_px}** ({gross_sp})\n"
                f"3. **Mayendedwe**: ~{freight_lbl} → **Phindu lamwene**: **MWK {net_lbl}**"
            )
            audio = f"Ngoma pa {local_hub} ni {local_px}, kwene ku {dest_hub} ni {dest_px}. Phindu lamwene ni Kwacha {net_lbl} pa kilogalamu."
        else:
            reply = (
                f"**Spatial Market Arbitrage Opportunities from {district}:**\n\n"
                f"1. **Local Hub ({local_hub})**: **{local_px}**\n"
                f"2. **Terminal Hub ({dest_hub})**: **{dest_px}** ({gross_sp} gross spread)\n"
                f"3. **Estimated Freight**: ~{freight_lbl} → **Net Arbitrage Margin**: **MWK {net_lbl}**\n\n"
                f"Pool grain with nearby cooperative members (5MT+ truckload) to access bulk wholesale buyers."
            )
            audio = f"Market arbitrage from {district}: {local_hub} trades at {local_px}, while {dest_hub} trades at {dest_px}, leaving {net_lbl} net of transport."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'market_arbitrage',
            'context_used': ctx_used,
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_storage_and_timing(self, msg: str, lang: str) -> dict:
        crop_slug = self._detect_crop_slug(msg)
        mkt = self.context.get('market_prices', {}).get(crop_slug, {})
        trend = mkt.get('trend', 'stable')
        cur_px = mkt.get('price')
        px_line = f"MWK {cur_px:,.0f}/kg" if cur_px else "harvest-low price"
        if lang == 'ch':
            reply = (
                f"**Kusunga M'matumba a PICS vs Kugulitsa Tsopano ({crop_slug.title()}):**\n\n"
                f"- **Mtengo wamakono**: {px_line} (trend: *{trend}*).\n"
                f"- **PICS Bags**: Zimateteza ku chiswe popanda mankhwala ndipo zimakulolani kusunga kwa miyezi 4–8 kufikira mitengo itakwera.\n"
                f"- **Malangizo**: {'Sungani m’matumba a PICS ngati simukufuna ndalama msanga.' if trend != 'falling' else 'Mitengo ikutsika — yang’anani wholesale hub.'}"
            )
            audio = "Matumba a PICS amateteza chimanga ku chiswe popanda mankhwala ndipo amakulolani kudikira mitengo itakwera."
        elif lang == 'tum':
            reply = (
                f"**Kusunga mu PICS Bags vs Kuguliska Sono ({crop_slug.title()}):**\n\n"
                f"- **Mtengo wa sono**: {px_line} (trend: *{trend}*).\n"
                f"- **PICS Bags**: Zikuvikilira ku chiswe kwambula mankhwala m'paka mitengo yikwere."
            )
            audio = "Matumba gha PICS ghakuvikilira ngoma ku chiswe kwambula mankhwala."
        else:
            reply = (
                f"**Sell Now vs Store Later — Hermetic PICS Protocol ({crop_slug.title()}):**\n\n"
                f"- **Current Reference Price**: {px_line} (trend: *{trend}*).\n"
                f"- **Dry Grain Rule**: Sun-dry to **<13% moisture** before sealing triple-layer PICS bags to prevent aflatoxin and weevil loss.\n"
                f"- **Commercial Tip**: Check the **30-Day Hold vs Sell** simulator on the Market Prices page to weigh storage gain against urgent cash needs."
            )
            audio = f"Dry grain below 13 percent moisture before sealing PICS bags. Current {crop_slug} reference is {px_line}."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'storage_timing',
            'context_used': [f"Market Trend: {trend}", "PICS Hermetic Storage Standard (<13% MC)"],
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_satellite_and_vra(self, msg: str, lang: str) -> dict:
        sat = self.context.get('satellite')
        if sat:
            ctx = [f"Parcel: {sat['parcel_name']}", f"NDVI: {sat['ndvi']:.2f}", f"Date: {sat['observed_date']}"]
            if lang == 'ch':
                reply = (
                    f"**Zotsatira za Satellite pa {sat['parcel_name']}:**\n\n"
                    f"- **NDVI**: **{sat['ndvi']:.2f}** ({sat['stress_level']})\n"
                    f"- **Chinyezi cha Dothi**: **{sat['moisture_pct']:.1f}%**\n"
                    f"- **Tsiku Lomaliza**: {sat['observed_date']}\n\n"
                    f"Gwiritsani ntchito tsamba la **Satellite Field Health** kuti muchepetse fetereza m'madera obiriwira kwambiri."
                )
                audio = f"Satellite pa {sat['parcel_name']} ikuwonetsa NDVI ya {sat['ndvi']:.2f} ndi chinyezi cha {sat['moisture_pct']:.0f} peresenti."
            elif lang == 'tum':
                reply = (
                    f"**Zya pa Satellite — {sat['parcel_name']}:**\n\n"
                    f"- **NDVI**: **{sat['ndvi']:.2f}** ({sat['stress_level']})\n"
                    f"- **Majinji mu Dongo**: **{sat['moisture_pct']:.1f}%**\n"
                    f"- **Dazi laumaliro**: {sat['observed_date']}"
                )
                audio = f"Satellite pa {sat['parcel_name']} yikulongora NDVI ya {sat['ndvi']:.2f}."
            else:
                reply = (
                    f"**Live Sentinel-2 Satellite Snapshot — {sat['parcel_name']} ({sat['area_ha']} ha):**\n\n"
                    f"- **Canopy Vigor (NDVI)**: **{sat['ndvi']:.2f}** — *{sat['stress_level']}*\n"
                    f"- **Topsoil Moisture**: **{sat['moisture_pct']:.1f}%**\n"
                    f"- **Latest Pass**: {sat['observed_date']}\n\n"
                    f"Open **Satellite Field Health** to generate your Variable-Rate Urea prescription and save bags on high-NDVI zones."
                )
                audio = f"Your satellite parcel {sat['parcel_name']} shows NDVI {sat['ndvi']:.2f} and {sat['moisture_pct']:.0f} percent soil moisture."
        else:
            ctx = ["Sentinel-2 Parcel Pending"]
            reply = (
                "No satellite parcel is mapped to this farm yet. Open **Satellite Field Health** to auto-provision your cadastral polygon and view Variable-Rate Urea zones."
                if lang == 'en' else
                "Palibe chithunzi cha satellite chomwe chapangidwa pa munda uwu. Tsegulani **Satellite Field Health** kuti muyambe."
            )
            audio = reply

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'satellite_vra',
            'context_used': ctx,
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_crop_selection_and_intercrop(self, msg: str, lang: str) -> dict:
        if lang == 'ch':
            reply = (
                "**Kusakaniza Mbewu (Intercropping):**\n\n"
                "1. Dzala mizere **2 ya Chimanga** ndi **2 ya Mtedza wa CG7** kapena Soya wa Tikolore.\n"
                "2. Mtedza umapanga nayitrojeni (**35–45 kg N/ha**) ndikuchepetsa Urea ndi ~30%.\n"
                "3. Imachepetsa udzu wa *Kaphulika (Striga)* ndikuteteza ndalama za banja nthawi ya chilala."
            )
            audio = "Dzala mizere iwiri ya chimanga ndi iwiri ya mtedza kuti muchepetse kugula fetereza ndi 30 peresenti."
        elif lang == 'tum':
            reply = (
                "**Kusazga Mbuto (Intercropping):**\n\n"
                "1. Pandani mizere **2 ya Ngoma** na **2 ya Syaba za CG7** panji Soya.\n"
                "2. Syaba zikupereka nayitrojeni (**35–45 kg N/ha**) na kuchepeska Urea."
            )
            audio = "Kusazga ngoma na syaba kukuchepeska ndalama za feteleza."
        else:
            reply = (
                "**Intercropping & Legume Rotation Strategy:**\n\n"
                "1. **Row Ratio**: Alternate **2 rows Maize (SC 403)** with **2 rows CG7 Groundnuts** or **Tikolore Soybeans**.\n"
                "2. **Nitrogen Fixation**: Fixes **35–45 kg N/ha**, cutting synthetic top-dress need by up to 30% next season.\n"
                "3. **Striga Suppression & Risk Buffer**: Suppresses witchweed and stabilizes household income during dry spells."
            )
            audio = "Alternate two rows of maize with two rows of groundnuts to fix nitrogen naturally and buffer income against drought."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'intercropping',
            'context_used': ["Chitedze Intercropping Strip Model", "BNF 35–45 kg N/ha"],
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_soil_and_moisture(self, msg: str, lang: str) -> dict:
        soil = self.context['soil']
        ph = self.context['soil_ph']
        ph_tag = f" (pH {ph:.1f})" if ph is not None else ""
        if lang == 'ch':
            reply = (
                f"**Kusunga Chinyezi pa Nthaka ya {soil}{ph_tag}:**\n\n"
                "1. **Tied Ridging**: Tsekani mizere patali pa mamita 2–3 kuti madzi asathamange.\n"
                "2. **Mulching**: Yikani zotsalira za mbewu pakati pa mizere (musatenthe!).\n"
                "3. **Manyowa**: Thirani matani 2–4/ha kuti nthaka isunge chinyezi."
            )
            audio = f"Pangani tied ridges ndikuyala zotsalira za mbewu kuti nthaka ya {soil} isunge chinyezi."
        elif lang == 'tum':
            reply = (
                f"**Kusunga Majinji mu Dongo la {soil}{ph_tag}:**\n\n"
                "1. **Tied Ridging**: Jalani mizere pa mamita 2–3 kuti maji ghalutenge mu misisi.\n"
                "2. **Mulching**: Gwiriskirani ntchito masamba na viswaka (mungawotchanga yayi!)."
            )
            audio = f"Pangani tied ridges na kuvika viswaka kuti dongo la {soil} lisunge majinji."
        else:
            reply = (
                f"**Moisture Conservation on {soil}{ph_tag}:**\n\n"
                "1. **Tied Ridging**: Build 20 cm furrow ties every 2–3 m to lift rainfall infiltration by up to 60%.\n"
                "2. **Surface Mulching**: Retain crop stover between ridges to cut evaporative loss by ~35%.\n"
                "3. **Compost / Manure**: Apply 3–5 t/ha to expand soil water-holding capacity."
            )
            audio = f"Build tied ridges every two to three metres and keep crop residue mulch on your {soil} soil."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'soil_moisture',
            'context_used': [f"Soil: {soil}{ph_tag}", "Conservation Agriculture Guide"],
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_insurance_queries(self, msg: str, lang: str) -> dict:
        ins = self.context.get('insurance')
        if ins:
            ctx = [f"Policy: {ins['policy_number']}", f"Station: {ins['station_source']}", f"Dry Days: {ins['observed_days']}/{ins['trigger_days']}"]
            if lang == 'ch':
                reply = (
                    f"**Inshuwaransi Yanu ({ins['policy_number']}):**\n\n"
                    f"- **Mbewu & Malo**: {ins['crop']} ({ins['coverage_ha']} ha)\n"
                    f"- **Ndalama Yotetezedwa**: **MWK {ins['sum_insured_mwk']:,.0f}** ({ins['provider']})\n"
                    f"- **Masiku Opanda Mvula**: **{ins['observed_days']} / {ins['trigger_days']}** (*{ins['station_source']}*)\n"
                    f"- **Mkhalidwe**: **{ins['status']}**"
                )
                audio = f"Policy yanu {ins['policy_number']} ili pa {ins['status']} ndi masiku {ins['observed_days']} pa {ins['trigger_days']} opanda mvula."
            elif lang == 'tum':
                reply = (
                    f"**Inshuwaransi Yinu ({ins['policy_number']}):**\n\n"
                    f"- **Mbuto & Munda**: {ins['crop']} ({ins['coverage_ha']} ha)\n"
                    f"- **Ndalama Yakuvikilirika**: **MWK {ins['sum_insured_mwk']:,.0f}**\n"
                    f"- **Mazuŵa ghalije Mvula**: **{ins['observed_days']} / {ins['trigger_days']}** (*{ins['station_source']}*)\n"
                    f"- **Status**: **{ins['status']}**"
                )
                audio = f"Policy yinu {ins['policy_number']} yili pa {ins['status']}."
            else:
                reply = (
                    f"**Your Live Parametric Insurance Policy ({ins['policy_number']}):**\n\n"
                    f"- **Coverage**: {ins['crop']} — **{ins['coverage_ha']} ha** (Sum insured: **MWK {ins['sum_insured_mwk']:,.0f}**)\n"
                    f"- **Trigger Progress**: **{ins['observed_days']} / {ins['trigger_days']} consecutive dry days** ({ins['station_source']})\n"
                    f"- **Status**: **{ins['status']}** via {ins['provider']}"
                    + (f" — Payout: **MWK {ins['payout_mwk']:,.0f}**" if ins['payout_mwk'] > 0 else "")
                )
                audio = f"Policy {ins['policy_number']} covers {ins['coverage_ha']} hectares of {ins['crop']}. Observed dry days: {ins['observed_days']} of {ins['trigger_days']}."
        else:
            ctx = ["No active policy linked"]
            reply = (
                "No parametric drought insurance policy is linked to this farm yet. Open **Drought Crop Insurance** or speak with your AEDO to enroll for satellite/weather-station dry-spell protection."
                if lang == 'en' else
                "Palibe inshuwaransi yolembetsedwa pa munda uwu pakali pano. Tsegulani **Drought Crop Insurance** kapena funsani AEDO wanu."
            )
            audio = reply

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'insurance',
            'context_used': ctx,
            'suggested_followups': self._default_followups(lang),
        }

    def _handle_unknown_agri_query(self, user_message: str, lang: str) -> dict:
        if lang == 'ch':
            reply = (
                "Ndi funso labwino la ulimi! Pakali pano ndili pa *Offline Mode* (palibe `GEMINI_API_KEY` mu `.env`), "
                "choncho sindili ndi yankho latsatanetsatane pa funso ili.\n\n"
                "Nditha kukuthandizani bwino pakali pano pa:\n"
                "- Nthawi yodzala, fetereza & soil pH, kuwerengera matumba a NPK/Urea\n"
                "- Zizindikiro za matenda (masamba achikasu, kufota), Fall Armyworm\n"
                "- Nkhuku, mbuzi, ng'ombe, nkhumba, nsomba & njuchi\n"
                "- Break-even checks, mitengo ya misika, PICS storage, NDVI & inshuwaransi"
            )
        elif lang == 'tum':
            reply = (
                "Ni funso liwemi la ulimi! Pano nili pa *Offline Mode* (palije `GEMINI_API_KEY`), "
                "kwene ningamovwirani pa mbuto, feteleza, matenda, viweto, break-even, misika, PICS, na inshuwaransi."
            )
        else:
            reply = (
                "That's a valid agricultural question, though I'm currently running in **offline mode** (no `GEMINI_API_KEY` is configured in `.env`), so I don't have a deep custom write-up for that exact phrasing yet.\n\n"
                "Try asking specifically about crops, symptoms (e.g. yellowing leaves, blight, wilt), livestock/poultry, irrigation, fertilizer calculations, break-even bids, or market arbitrage — or add `GEMINI_API_KEY` to `.env` to unlock full Gemini reasoning."
            )
        return {
            'reply': reply,
            'audio_text': reply.replace('**', '').replace('`', '')[:300],
            'category': 'general_advisory',
            'context_used': [],
            'suggested_followups': [],
        }

    def _handle_general_farm_advisory(self, msg: str, lang: str) -> dict:
        if lang == 'ch':
            reply = "Moni! Ndine **Mlimi AI**. Ndingakuthandizeni bwanji pa ulimi wanu lero?"
            audio = "Moni! Ndine Mlimi AI. Ndingakuthandizeni bwanji pa ulimi wanu lero?"
        elif lang == 'tum':
            reply = "Monile! Ndine **Mlimi AI**. Ningamovwirani wuli pa ulimi winu muhanya uno?"
            audio = "Monile! Ndine Mlimi AI. Ningamovwirani wuli?"
        else:
            reply = "Hi! I'm **Mlimi AI**. Ask me anything about agriculture — crops, soils, pests, livestock, irrigation, storage, or markets."
            audio = "Hi! I am Mlimi AI. Ask me anything about agriculture."

        return {
            'reply': reply,
            'audio_text': audio,
            'category': 'general_advisory',
            'context_used': [],
            'suggested_followups': self._default_followups(lang),
        }
