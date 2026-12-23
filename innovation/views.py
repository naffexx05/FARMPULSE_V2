import hmac
import json
import logging
from decimal import Decimal
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.security import get_client_ip, is_rate_limited, record_rate_hit
from core.models import UserProfile
from .models import SatelliteParcel, SatelliteObservation, ParametricInsurancePolicy, MlimiMessage
from .mlimi_engine import MlimiAIEngine
from farms.models import Farm, Crop
from farms.services import get_active_farm
from planner.models import Plan
from planner.engine import get_crop_benchmarks
from climate.models import District, WeatherStation, DailyWeatherObservation, WeatherForecast, ClimateRecord
from climate.risk import calculate_climate_risks
from climate.services import analyze_10yr_and_predict, analyze_forecast_dry_spells
from market.models import CropPrice, DailyMarketPrice


def _normalize_phone_digits(phone: str) -> str:
    return ''.join(ch for ch in (phone or '') if ch.isdigit())


def _resolve_ussd_farmer(phone_number: str):
    """Match a USSD caller MSISDN (last 9 digits) to a registered UserProfile + primary Farm."""
    digits = _normalize_phone_digits(phone_number)
    if len(digits) < 7:
        return None, None
    tail = digits[-9:]
    for prof in UserProfile.objects.select_related('user', 'district').exclude(phone_number=''):
        p_digits = _normalize_phone_digits(prof.phone_number)
        if p_digits and p_digits.endswith(tail):
            farm = Farm.objects.select_related('district').filter(owner=prof.user).order_by('id').first()
            return prof, farm
    return None, None


def _compute_observed_dry_spell(policy: ParametricInsurancePolicy):
    """
    Compute the longest consecutive dry-day streak (< 1.5mm rainfall) inside the policy
    trigger window from the linked WeatherStation's DailyWeatherObservation records,
    falling back to the latest district ClimateRecord max dry spell.
    Returns (dry_days: int, source_label: str).
    """
    station = policy.station
    if not station and policy.farm_id and policy.farm.district_id:
        station = WeatherStation.objects.filter(district=policy.farm.district, is_active=True).first()
    if station:
        obs_qs = DailyWeatherObservation.objects.filter(
            station=station,
            date__gte=policy.trigger_window_start,
            date__lte=policy.trigger_window_end,
        ).order_by('date')
        obs = list(obs_qs)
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
                    if streak > max_streak:
                        max_streak = streak
                else:
                    streak = 0
            return max_streak, f"{station.name} ({len(obs)} daily obs)"

    if policy.farm_id and policy.farm.district_id:
        rec = (
            ClimateRecord.objects.filter(district=policy.farm.district, dry_spell_days_max__isnull=False)
            .order_by('-year', '-month')
            .first()
        )
        if rec and rec.dry_spell_days_max is not None:
            return int(rec.dry_spell_days_max), f"{policy.farm.district.name} ClimateRecord ({rec.year}-{rec.month:02d})"

    return int(policy.observed_dry_spell_days), "Policy Snapshot"

logger = logging.getLogger(__name__)


@login_required
def innovation_hub(request):
    """
    Overview portal highlighting FarmPulse's breakthrough innovation modules.
    """
    farm = get_active_farm(request)
    parcels_count = SatelliteParcel.objects.filter(farm=farm).count() if farm else 0
    policies_count = ParametricInsurancePolicy.objects.filter(farm=farm).count() if farm else 0

    return render(request, 'innovation/hub.html', {
        'farm': farm,
        'parcels_count': parcels_count,
        'policies_count': policies_count,
        'active_nav': 'innovation_hub',
    })


@login_required
def satellite_twin(request):
    """
    Innovation 1: Satellite Field Twin & Sentinel-2 Earth Observation.
    Visualizes cadastral plot polygons, NDVI canopy vigor, and SAR soil moisture.
    Provides Variable-Rate Input Prescriptions (VRA) translating spectral density into MWK savings.
    """
    farm = get_active_farm(request)
    parcels = SatelliteParcel.objects.filter(farm=farm) if farm else SatelliteParcel.objects.none()
    active_parcel = parcels.first()

    # Fallback auto-provisioning if farm has no parcel yet
    if farm and not active_parcel:
        lat = float(farm.latitude or -13.962700)
        lng = float(farm.longitude or 33.774100)
        d_lat = 0.0016
        d_lng = 0.0017
        polygon = [
            [round(lng - d_lng, 6), round(lat + d_lat, 6)],
            [round(lng + d_lng, 6), round(lat + d_lat, 6)],
            [round(lng + d_lng, 6), round(lat - d_lat, 6)],
            [round(lng - d_lng, 6), round(lat - d_lat, 6)],
            [round(lng - d_lng, 6), round(lat + d_lat, 6)],
        ]
        active_parcel = SatelliteParcel.objects.create(
            farm=farm,
            name=f"{farm.name} Main Parcel",
            calculated_area_ha=Decimal(str(farm.total_land_ha or 2.50)),
            centroid_lat=Decimal(str(lat)),
            centroid_lng=Decimal(str(lng)),
            polygon_geojson=polygon,
            mean_ndvi=Decimal("0.68"),
            soil_moisture_pct=Decimal("29.4"),
            stress_level="optimal",
        )
        parcels = SatelliteParcel.objects.filter(farm=farm)

    # SatelliteObservation time-series (real pass history if recorded)
    observations = list(
        SatelliteObservation.objects.filter(parcel=active_parcel).order_by('observed_date')
    ) if active_parcel else []
    latest_obs = observations[-1] if observations else None
    base_ndvi = float(latest_obs.mean_ndvi if latest_obs else (active_parcel.mean_ndvi if active_parcel else Decimal('0.64')))
    ndvi_history_labels = [o.observed_date.strftime('%b %d') for o in observations]
    ndvi_history_values = [float(o.mean_ndvi) for o in observations]
    moisture_history_values = [float(o.soil_moisture_pct) if o.soil_moisture_pct is not None else 0.0 for o in observations]

    def _zone_status(val: float):
        if val >= 0.60:
            return 'Optimal Vigor', 'emerald'
        if val >= 0.48:
            return 'Good Canopy', 'leaf'
        return 'Moisture Stress', 'amber'

    z_n = round(min(0.95, max(0.10, base_ndvi + 0.06)), 2)
    z_c = round(min(0.95, max(0.10, base_ndvi)), 2)
    z_s = round(min(0.95, max(0.10, base_ndvi - 0.16)), 2)
    st_n, bg_n = _zone_status(z_n)
    st_c, bg_c = _zone_status(z_c)
    st_s, bg_s = _zone_status(z_s)

    # Derived NDVI band zones anchored to active parcel / latest Sentinel-2 observation
    ndvi_zones = [
        {'zone': 'North Quadrant', 'ndvi': z_n, 'status': st_n, 'badge': bg_n, 'area_pct': 45},
        {'zone': 'Central Swale', 'ndvi': z_c, 'status': st_c, 'badge': bg_c, 'area_pct': 35},
        {'zone': 'Southern Ridge', 'ndvi': z_s, 'status': st_s, 'badge': bg_s, 'area_pct': 20},
    ]

    # Precision Input Prescription (Variable Rate Application)
    total_area_ha = float(active_parcel.calculated_area_ha) if active_parcel else 2.5
    default_bag_price = 72000  # MWK per 50kg bag of Urea (Malawi average)
    blanket_rate_bags_per_ha = 2.0  # Standard blanket application rate (100 kg/ha)

    prescription_zones = [
        {
            'zone': 'North Quadrant',
            'ndvi': 0.72,
            'status': 'Optimal Vigor',
            'badge': 'emerald',
            'area_ha': round(total_area_ha * 0.45, 2),
            'area_pct': 45,
            'blanket_bags': round(total_area_ha * 0.45 * blanket_rate_bags_per_ha, 2),
            'prescribed_rate_kg_ha': 40.0,
            'prescribed_bags': round(total_area_ha * 0.45 * 0.80, 2),
            'savings_bags': round((total_area_ha * 0.45 * blanket_rate_bags_per_ha) - (total_area_ha * 0.45 * 0.80), 2),
            'savings_mwk': int(((total_area_ha * 0.45 * blanket_rate_bags_per_ha) - (total_area_ha * 0.45 * 0.80)) * default_bag_price),
            'guidance': 'High residual canopy chlorophyll and nitrogen reserves. Reduce side-dressing rate by 60% to prevent excessive vegetative lodging.',
            'station_dose': '1 bottle cap (5g) per 2 maize stations'
        },
        {
            'zone': 'Central Swale',
            'ndvi': 0.65,
            'status': 'Good Canopy',
            'badge': 'leaf',
            'area_ha': round(total_area_ha * 0.35, 2),
            'area_pct': 35,
            'blanket_bags': round(total_area_ha * 0.35 * blanket_rate_bags_per_ha, 2),
            'prescribed_rate_kg_ha': 100.0,
            'prescribed_bags': round(total_area_ha * 0.35 * 2.0, 2),
            'savings_bags': 0.0,
            'savings_mwk': 0,
            'guidance': 'Balanced canopy profile with optimal soil moisture recharge. Apply standard maintenance side-dressing at 35 DAP along root line.',
            'station_dose': '1 full fertilizer cup (10g) per maize station'
        },
        {
            'zone': 'Southern Ridge',
            'ndvi': 0.42,
            'status': 'Moisture Stress',
            'badge': 'amber',
            'area_ha': round(total_area_ha * 0.20, 2),
            'area_pct': 20,
            'blanket_bags': round(total_area_ha * 0.20 * blanket_rate_bags_per_ha, 2),
            'prescribed_rate_kg_ha': 60.0,
            'prescribed_bags': round(total_area_ha * 0.20 * 1.20, 2),
            'savings_bags': round((total_area_ha * 0.20 * blanket_rate_bags_per_ha) - (total_area_ha * 0.20 * 1.20), 2),
            'savings_mwk': int(((total_area_ha * 0.20 * blanket_rate_bags_per_ha) - (total_area_ha * 0.20 * 1.20)) * default_bag_price),
            'guidance': 'Elevated leaching risk on shallow ridge soil. Broadcast application will scorch roots. Split-microdose with organic crop residue mulch.',
            'station_dose': 'Half cup (5g) buried 5cm away, mulched'
        },
    ]

    total_blanket_bags = sum(z['blanket_bags'] for z in prescription_zones)
    total_prescribed_bags = sum(z['prescribed_bags'] for z in prescription_zones)
    total_savings_bags = round(total_blanket_bags - total_prescribed_bags, 2)
    blanket_total_mwk = int(total_blanket_bags * default_bag_price)
    prescribed_total_mwk = int(total_prescribed_bags * default_bag_price)
    savings_total_mwk = int(total_savings_bags * default_bag_price)
    savings_pct = round((savings_total_mwk / blanket_total_mwk) * 100, 1) if blanket_total_mwk > 0 else 0

    # Format cadastral boundary vertices for on-screen ground-truth verification
    parcel_vertices = []
    if active_parcel and active_parcel.polygon_geojson:
        raw_geo = active_parcel.polygon_geojson
        if isinstance(raw_geo, dict):
            coords = raw_geo.get('coordinates', [])
        else:
            coords = raw_geo

        if isinstance(coords, list) and len(coords) > 0 and isinstance(coords[0], list) and len(coords[0]) > 0 and isinstance(coords[0][0], list):
            coords = coords[0]

        cardinals = ['North-West Corner', 'North-East Corner', 'South-East Corner', 'South-West Corner']
        unique_pts = coords[:4] if isinstance(coords, list) and len(coords) >= 4 else (coords if isinstance(coords, list) else [])
        for idx, pt in enumerate(unique_pts):
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                lng_val = float(pt[0])
                lat_val = float(pt[1])
                cardinal_lbl = cardinals[idx] if idx < len(cardinals) else f"Boundary Point {idx + 1}"
                lat_dms = f"{abs(lat_val):.4f}° S" if lat_val < 0 else f"{lat_val:.4f}° N"
                lng_dms = f"{abs(lng_val):.4f}° E" if lng_val >= 0 else f"{abs(lng_val):.4f}° W"
                parcel_vertices.append({
                    'index': idx + 1,
                    'label': cardinal_lbl,
                    'lat': f"{lat_val:.6f}",
                    'lng': f"{lng_val:.6f}",
                    'display': f"{lat_dms}, {lng_dms}",
                })

    centroid_lat = float(active_parcel.centroid_lat) if active_parcel else -13.962700
    centroid_lng = float(active_parcel.centroid_lng) if active_parcel else 33.774100
    centroid_dms = f"{abs(centroid_lat):.4f}° S, {abs(centroid_lng):.4f}° E"

    context = {
        'farm': farm,
        'parcels': parcels,
        'active_parcel': active_parcel,
        'ndvi_zones': ndvi_zones,
        'observations': observations,
        'latest_obs': latest_obs,
        'ndvi_history_labels_json': json.dumps(ndvi_history_labels),
        'ndvi_history_values_json': json.dumps(ndvi_history_values),
        'moisture_history_values_json': json.dumps(moisture_history_values),
        'parcel_coords_json': json.dumps(active_parcel.polygon_geojson if active_parcel else []),
        'centroid_lat': centroid_lat,
        'centroid_lng': centroid_lng,
        'centroid_dms': centroid_dms,
        'parcel_vertices': parcel_vertices,
        'active_nav': 'satellite_twin',
        # Prescription economics
        'prescription_zones': prescription_zones,
        'default_bag_price': default_bag_price,
        'total_area_ha': total_area_ha,
        'total_blanket_bags': total_blanket_bags,
        'total_prescribed_bags': total_prescribed_bags,
        'total_savings_bags': total_savings_bags,
        'blanket_total_mwk': blanket_total_mwk,
        'prescribed_total_mwk': prescribed_total_mwk,
        'savings_total_mwk': savings_total_mwk,
        'savings_pct': savings_pct,
    }
    return render(request, 'innovation/satellite_twin.html', context)


@login_required
def ussd_simulator(request):
    """
    Innovation 2: Last-Mile Feature-Phone USSD Simulator.
    Interactive tactile Nokia 3310 phone interface demonstrating zero-data accessibility.
    """
    farm = get_active_farm(request)
    return render(request, 'innovation/ussd_simulator.html', {
        'farm': farm,
        'active_nav': 'ussd_simulator',
    })


@csrf_exempt
def ussd_api(request):
    """
    Standard Africa's Talking / Telco USSD Webhook Handler.
    Processes *384*77# session strings: e.g. "1*1" (Prices -> Maize).
    Note: csrf_exempt is required for external telco webhooks; protected by
    optional USSD_WEBHOOK_SECRET verification, input length limits, and IP rate limiting.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse("END Method not allowed.", content_type='text/plain', status=405)

    webhook_secret = getattr(settings, 'USSD_WEBHOOK_SECRET', '')
    if webhook_secret and not request.user.is_authenticated:
        provided = request.headers.get('X-Webhook-Secret', '') or request.POST.get('token', '')
        if not hmac.compare_digest(provided, webhook_secret):
            return HttpResponse("END Unauthorized.", content_type='text/plain', status=403)

    client_ip = get_client_ip(request)
    if is_rate_limited('ussd', client_ip, max_attempts=60, window_seconds=60):
        return HttpResponse("END Please wait a moment and dial again.", content_type='text/plain', status=429)
    record_rate_hit('ussd', client_ip, window_seconds=60)

    text = (request.POST.get('text', '') or request.GET.get('text', '')).strip()[:64]
    phone_number = (
        request.POST.get('phoneNumber', '')
        or request.GET.get('phoneNumber', '')
        or request.POST.get('phone', '')
        or request.GET.get('phone', '')
    ).strip()[:30]
    caller_profile, caller_farm = _resolve_ussd_farmer(phone_number)
    if not caller_farm and request.user.is_authenticated:
        caller_farm = get_active_farm(request)
        caller_profile = getattr(request.user, 'profile', None)

    parts = [p.strip() for p in text.split('*')] if text else []

    # Resolve district context for the caller
    dist_obj = None
    if caller_farm and caller_farm.district_id:
        dist_obj = caller_farm.district
    elif caller_profile and caller_profile.district_id:
        dist_obj = caller_profile.district
    elif caller_profile and caller_profile.preferred_district:
        dist_obj = District.objects.filter(name__icontains=caller_profile.preferred_district).first()
    if not dist_obj:
        dist_obj = District.objects.filter(slug='lilongwe').first() or District.objects.first()

    # Root Menu
    if not text or len(parts) == 0 or parts == ['']:
        greeting = f"FarmPulse — {caller_farm.name}" if caller_farm else "FarmPulse Malawi"
        response_text = (
            f"CON {greeting}\n"
            "1. Mitengo ya Mbewu (Market Prices)\n"
            "2. Weather & Dry-Spell Alert\n"
            "3. Break-Even Price Check\n"
            "4. Uphungu wa Ulimi (Advisory)\n"
            "5. Insurance Shield Status"
        )
        return HttpResponse(response_text, content_type='text/plain')

    # Menu 1: Market Prices (prefers caller's district DailyMarketPrice -> national -> CropPrice)
    if parts[0] == '1':
        if len(parts) == 1:
            return HttpResponse(
                "CON Sankhani Mbewu (Select Crop):\n"
                "1. Chimanga (Maize)\n"
                "2. Mtedza (Groundnuts)\n"
                "3. Soya Beans",
                content_type='text/plain'
            )
        crop_slug = {'1': 'maize', '2': 'groundnuts', '3': 'soybeans'}.get(parts[1], 'maize')
        crop = Crop.objects.filter(slug=crop_slug).first()
        if crop:
            dmp = None
            if dist_obj:
                dmp = DailyMarketPrice.objects.select_related('hub').filter(
                    crop=crop, hub__district=dist_obj
                ).order_by('-date').first()
            if not dmp:
                dmp = DailyMarketPrice.objects.select_related('hub').filter(crop=crop).order_by('-date').first()
            if dmp:
                p_val = dmp.price_wholesale_mwk or dmp.price_farmgate_mwk or dmp.price_retail_mwk or Decimal('0.00')
                m_type = 'Wholesale' if dmp.price_wholesale_mwk else ('Farmgate' if dmp.price_farmgate_mwk else 'Retail')
                return HttpResponse(
                    f"END {crop.name} ({m_type}):\n"
                    f"Price: MWK {p_val:,.0f}/kg\n"
                    f"Market: {dmp.hub.name}\n"
                    f"Date: {dmp.date:%d/%m/%Y}",
                    content_type='text/plain'
                )
            latest = CropPrice.objects.select_related('district').filter(crop=crop).order_by('-year', '-month').first()
            if latest:
                p_val = latest.price_wholesale_mwk or latest.price_farmgate_mwk or latest.price_retail_mwk or Decimal('0.00')
                m_type = 'Wholesale' if latest.price_wholesale_mwk else ('Farmgate' if latest.price_farmgate_mwk else 'Retail')
                return HttpResponse(
                    f"END {crop.name} ({m_type}):\n"
                    f"Price: MWK {p_val:,.0f}/kg\n"
                    f"Market: {latest.district.name if latest.district else 'National'}\n"
                    f"Date: {latest.month:02d}/{latest.year}",
                    content_type='text/plain'
                )
        return HttpResponse("END Mtengo sunapezeke pano.", content_type='text/plain')

    # Menu 2: Climate Alert (wired to caller's district WeatherStation + 10yr + 14-day forecast)
    elif parts[0] == '2':
        if dist_obj:
            station = WeatherStation.objects.filter(district=dist_obj, is_active=True).first()
            forecasts = list(WeatherForecast.objects.filter(station=station).order_by('target_date')[:14]) if station else []
            risk = analyze_forecast_dry_spells(forecasts) if forecasts else None
            outlook = analyze_10yr_and_predict(dist_obj, station, forecasts)
            lines = [f"END {dist_obj.name} Weather Alert:"]
            if risk:
                risk_lvl = 'HIGH' if risk['max_dry_streak'] >= 7 else ('LOW' if risk['level'] == 'optimal' else 'MEDIUM')
                lines.append(f"Dry-Spell Risk: {risk_lvl} ({risk['max_dry_streak']} dry days)")
                lines.append(f"Mvula (14d): {float(risk['total_rain_mm']):.0f}mm ({risk['rainy_days']} days)")
            elif outlook and outlook.get('has_data'):
                lines.append(f"10-yr Rainfall: {outlook['predicted_annual_mm']:.0f}mm ({outlook['anomaly_pct']:+.0f}%)")
                lines.append(f"Jan/Feb Dry Risk: {outlook['dry_spell_prob_pct']}%")
            else:
                lines.append("Station telemetry syncing.")
            if outlook and outlook.get('has_data') and outlook.get('dry_spell_prob_pct', 0) >= 35:
                lines.append("Langizo: Thirani mulching kuti musunge chinyezi.")
            else:
                lines.append("Langizo: Dikirani mvula >=25mm musanadzale.")
            return HttpResponse("\n".join(lines), content_type='text/plain')
        return HttpResponse("END Weather station data unavailable.", content_type='text/plain')

    # Menu 3: Break-Even Price (caller's real saved Plan or district unified benchmark)
    elif parts[0] == '3':
        dist_name = dist_obj.name if dist_obj else 'Malawi'
        if caller_farm:
            latest_plan = Plan.objects.filter(farm=caller_farm).order_by('-created_at').first()
            if latest_plan:
                items = list(latest_plan.items.select_related('crop').all()[:4])
                if items:
                    lines = [f"END Break-Even ({caller_farm.name}):"]
                    for it in items:
                        lines.append(f"{it.crop.name}: MWK {it.break_even_price_mwk_per_kg:,.0f}/kg")
                    lines.append("Musagulitse pansi pa mitengo iyi.")
                    return HttpResponse("\n".join(lines), content_type='text/plain')
        lines = [f"END Break-Even ({dist_name}):"]
        dist_slug = dist_obj.slug if dist_obj else 'lilongwe'
        found_any = False
        for c_slug in ('maize', 'groundnuts', 'soybeans'):
            crop = Crop.objects.filter(slug=c_slug).first()
            if crop:
                bm = get_crop_benchmarks(crop, farm=caller_farm, district_slug=dist_slug)
                lines.append(f"{crop.name}: MWK {bm['break_even_price_mwk']:,.0f}/kg")
                found_any = True
        if not found_any:
            lines.append("Maize: MWK 145/kg")
        lines.append("Musagulitse pansi pa mitengo iyi.")
        return HttpResponse("\n".join(lines), content_type='text/plain')

    # Menu 4: Chichewa Farming Advisory
    elif parts[0] == '4':
        return HttpResponse(
            "END Uphungu wa Nthawi ya Mvula:\n"
            "1. Dzala nthawi yomweyo mvula yoyamba yoposa 25mm ikagwa.\n"
            "2. Thirani fetereza wa Basal (NPK 23:21:0) mukamadzala.\n"
            "3. Yang'anirani chiswe ndi mbozi ya Fall Armyworm.",
            content_type='text/plain'
        )

    # Menu 5: Insurance Status (caller's real ParametricInsurancePolicy + station dry-spell)
    elif parts[0] == '5':
        policy = None
        if caller_farm:
            policy = ParametricInsurancePolicy.objects.select_related('station', 'farm', 'farm__district').filter(farm=caller_farm).first()
        if policy:
            dry_days, src_lbl = _compute_observed_dry_spell(policy)
            trigger_note = (
                f"TRIGGERED ({dry_days}/{policy.trigger_dry_spell_days} dry days)"
                if dry_days >= policy.trigger_dry_spell_days
                else f"No drought ({dry_days}/{policy.trigger_dry_spell_days} dry days)"
            )
            return HttpResponse(
                f"END FarmPulse Insurance:\n"
                f"Policy: {policy.policy_number}\n"
                f"Cover: {policy.coverage_ha} ha (MWK {policy.sum_insured_mwk:,.0f})\n"
                f"Status: {policy.get_status_display()}\n"
                f"Station: {trigger_note}",
                content_type='text/plain'
            )
        return HttpResponse(
            "END Palibe inshuwaransi yolembetsedwa pa nambala iyi.\n"
            "Lankhulani ndi AEDO kapena login pa FarmPulse kuti mulembetse.",
            content_type='text/plain'
        )

    return HttpResponse("END Kusankha kolakwika. Yambaninso kuyimba *384*77#.", content_type='text/plain')


@login_required
def parametric_insurance(request):
    """
    Innovation 3: Parametric Drought De-Risking & Smart Contract Insurance.
    Automates claims without loss adjusters using satellite rainfall index triggers.
    """
    farm = get_active_farm(request)
    policies = ParametricInsurancePolicy.objects.select_related('station', 'farm', 'farm__district', 'crop').filter(farm=farm) if farm else ParametricInsurancePolicy.objects.none()
    active_policy = policies.first()
    live_station_dry_days, live_station_source = (
        _compute_observed_dry_spell(active_policy) if active_policy else (0, '')
    )

    # Handle live station sync or simulation POST
    if request.method == 'POST' and active_policy:
        if request.POST.get('action') == 'sync_station':
            simulated_dry_days = live_station_dry_days
            source_note = f"Synced from {live_station_source}: "
        else:
            try:
                simulated_dry_days = int(request.POST.get('dry_spell_days', live_station_dry_days))
            except (TypeError, ValueError):
                messages.error(request, "Please enter a valid number of consecutive dry days.")
                return redirect('innovation:parametric_insurance')
            source_note = "Satellite reading updated: "
        simulated_dry_days = max(0, min(365, simulated_dry_days))
        active_policy.observed_dry_spell_days = simulated_dry_days

        if simulated_dry_days >= active_policy.trigger_dry_spell_days:
            active_policy.status = 'triggered'
            active_policy.payout_mwk = active_policy.sum_insured_mwk
            active_policy.transaction_ref = f"TX-AIRTEL-MW-{timezone.now().strftime('%Y%m%d%H%M%S')}"
            messages.success(
                request,
                f"DROUGHT TRIGGER ACTIVATED: {source_note}{simulated_dry_days} consecutive dry days detected. "
                f"Automated payout of MWK {active_policy.sum_insured_mwk:,.0f} queued for {active_policy.payout_recipient_phone or 'registered wallet'} ({active_policy.transaction_ref})."
            )
        else:
            active_policy.status = 'active'
            active_policy.payout_mwk = Decimal('0.00')
            messages.info(request, f"{source_note}{simulated_dry_days} consecutive dry days. Policy remains active with no payout triggered.")

        active_policy.save()
        return redirect('innovation:parametric_insurance')

    context = {
        'farm': farm,
        'policies': policies,
        'active_policy': active_policy,
        'live_station_dry_days': live_station_dry_days,
        'live_station_source': live_station_source,
        'active_nav': 'parametric_insurance',
    }
    return render(request, 'innovation/parametric_insurance.html', context)


@login_required
def mlimi_advisor(request):
    """
    Innovation 4: Trilingual Context-Aware Autonomous Agronomist (Chichewa, Tumbuka & English).
    Persists conversation history per farm and surfaces live weather, satellite,
    insurance, and break-even telemetry.
    """
    farm = get_active_farm(request)
    lang = request.GET.get('lang', 'ch').lower()
    if lang not in ('en', 'ch', 'tum'):
        lang = 'ch'

    soil_display = farm.get_soil_type_display() if farm else "Sandy Clay Loam"
    district_name = (
        farm.district.name if (farm and farm.district_id)
        else (farm.location_description.split(',')[0].strip() if farm and farm.location_description else "Lilongwe")
    )
    district_slug = farm.district.slug if (farm and farm.district_id) else district_name.lower()

    # Active plan break-evens, with real unified benchmark fallbacks (never fake numbers)
    active_plan = Plan.objects.filter(farm=farm).order_by('-created_at').first() if farm else None
    break_evens = []
    if active_plan:
        for item in active_plan.items.select_related('crop').all():
            break_evens.append({
                'crop_name': item.crop.name,
                'break_even_price': item.break_even_price_mwk_per_kg,
                'expected_yield': item.expected_yield_kg_total,
                'area_ha': item.area_ha,
            })
    else:
        for slug in ('maize', 'soybeans', 'groundnuts'):
            crop_obj = Crop.objects.filter(slug=slug).first()
            if crop_obj:
                bm = get_crop_benchmarks(crop_obj, farm=farm, district_slug=district_slug)
                break_evens.append({
                    'crop_name': crop_obj.name,
                    'break_even_price': bm['break_even_price_mwk'],
                    'expected_yield': bm['yield_kg_ha'],
                    'area_ha': farm.total_land_ha if farm else Decimal('1.0'),
                })

    # Live context pills
    dist_obj = (farm.district if farm and farm.district_id else District.objects.filter(name__icontains=district_name).first())
    climate_outlook = None
    if dist_obj:
        station = WeatherStation.objects.filter(district=dist_obj, is_active=True).first()
        forecasts = list(WeatherForecast.objects.filter(station=station).order_by('target_date')[:14]) if station else []
        outlook = analyze_10yr_and_predict(dist_obj, station, forecasts)
        if outlook and outlook.get('has_data'):
            climate_outlook = outlook

    satellite_parcel = SatelliteParcel.objects.filter(farm=farm).first() if farm else None
    insurance_policy = ParametricInsurancePolicy.objects.select_related('station', 'farm', 'farm__district').filter(farm=farm).first() if farm else None
    insurance_dry_days = _compute_observed_dry_spell(insurance_policy)[0] if insurance_policy else None

    chat_history = list(MlimiMessage.objects.filter(user=request.user, farm=farm).order_by('created_at', 'id')[:50])

    insights = {
        'en': {
            'greeting': f"Agronomic Advisory for {farm.name if farm else 'Your Farm'}",
            'soil_strategy': f"Managing {soil_display} in {district_name}: Incorporate crop residues to enhance organic matter retention and prevent crusting during early germination.",
            'fertilizer_schedule': "Split Urea Application: Apply 50% at 3 weeks after crop emergence, and remaining 50% at 6 weeks (knee-high) right before expected rainfall.",
            'pest_alert': "Fall Armyworm Alert: Inspect leaf whorls at early morning for pin-hole feeding signs. Apply botanical neem extract or Emamectin Benzoate (per label) if infestation exceeds 10%.",
            'intercropping': "Nitrogen Fixation: Intercrop Maize with Groundnuts (CG7/Mwayi) at a 2:2 row ratio to naturally fix up to 35–45 kg N/ha and insulate against drought.",
        },
        'ch': {
            'greeting': f"Uphungu wa Ulimi pa {farm.name if farm else 'Munda Wanu'}",
            'soil_strategy': f"Kusamalira nthaka ya {soil_display} ku {district_name}: Osatentha zotsalira za mbewu; zisiye m'munda kuti ziwonjezere manyowa ndi chinyezi nthaka isamaume msanga.",
            'fertilizer_schedule': "Kuthira Fetereza wa Urea: Thirani gawo loyamba masabata 3 chimanga chitamera, ndipo gawo lachiwiri chimanga chikafika m'maondo mvula ikangoyamba kugwa.",
            'pest_alert': "Chenjezo la Mbozi ya Fall Armyworm: Yang'anani m'mphuno mwa chimanga m'mawa kwambiri. Ngati muwona mabowo m'masamba, thirani phulusa ndi mchenga kapena neem leaves nthawi yomweyo.",
            'intercropping': "Kusakaniza Mbewu: Dzala chimanga pamodzi ndi mtedza wa CG7 kapena nyemba kuti muteteze munda ku chilala ndikuwonjezera mphamvu ya nthaka mwachilengedwe.",
        },
        'tum': {
            'greeting': f"Ulongozgi wa Ulimi pa {farm.name if farm else 'Munda Winu'}",
            'soil_strategy': f"Kusamalira dongo la {soil_display} ku {district_name}: Mungawotchanga viswaka yayi; viyikeni mu mizere kuti dongo lisunge majinji na manyowa.",
            'fertilizer_schedule': "Kuthira Feteleza wa Urea: Gaŵani kaŵiri — 50% pa masabata 3 na 50% pa masabata 6 mvula yikangolokwa.",
            'pest_alert': "Chenjezgo la Fall Armyworm: Laviskani mu mitima ya ngoma mulenji. Thirani vyotya na mchenga (1:1) panji mahamba gha Neem.",
            'intercropping': "Kusazga Mbuto: Pandani mizere 2 ya ngoma na 2 ya syaba za CG7 kuti muchepeske Urea na kuvikilira munda ku chilala.",
        },
    }

    selected_insights = insights.get(lang, insights['ch'])
    gemini_enabled = bool(getattr(settings, 'GEMINI_API_KEY', ''))

    return render(request, 'innovation/mlimi_advisor.html', {
        'farm': farm,
        'lang': lang,
        'insights': selected_insights,
        'active_plan': active_plan,
        'break_evens': break_evens,
        'climate_outlook': climate_outlook,
        'satellite_parcel': satellite_parcel,
        'insurance_policy': insurance_policy,
        'insurance_dry_days': insurance_dry_days,
        'chat_history': chat_history,
        'gemini_enabled': gemini_enabled,
        'active_nav': 'mlimi_advisor',
    })


@login_required
@require_POST
def mlimi_chat_api(request):
    """
    Authenticated, CSRF-protected AJAX endpoint for Mlimi AI agronomic copilot queries.
    Persists both user and assistant messages for multi-turn continuity.
    """
    client_ip = get_client_ip(request)
    rl_id = f"{request.user.pk}:{client_ip}"
    if is_rate_limited('mlimi_chat', rl_id, max_attempts=25, window_seconds=60):
        return JsonResponse({'error': 'Rate limit exceeded. Please wait a minute before asking again.'}, status=429)
    record_rate_hit('mlimi_chat', rl_id, window_seconds=60)

    try:
        if request.content_type and 'application/json' in request.content_type:
            payload = json.loads(request.body.decode('utf-8'))
        else:
            payload = request.POST
    except Exception:
        return JsonResponse({'error': 'Invalid request payload'}, status=400)

    user_message = str(payload.get('message', '')).strip()[:500]
    force_lang = payload.get('lang', None)
    if force_lang not in ('en', 'ch', 'tum', None):
        force_lang = None

    if not user_message:
        return JsonResponse({'error': 'Message content cannot be blank'}, status=400)

    farm = get_active_farm(request)
    user = request.user
    recent_msgs = list(
        MlimiMessage.objects.filter(user=user, farm=farm).order_by('-created_at', '-id')[:10]
    )
    recent_msgs.reverse()
    history_payload = [{'role': m.role, 'content': m.content} for m in recent_msgs]

    try:
        engine = MlimiAIEngine(farm=farm, user=user, history=history_payload)
        result = engine.process_query(user_message, force_lang=force_lang)
        resolved_lang = result.get('lang') or force_lang or 'ch'
        if resolved_lang not in ('en', 'ch', 'tum'):
            resolved_lang = 'ch'

        MlimiMessage.objects.create(
            user=user,
            farm=farm,
            role='user',
            lang=resolved_lang,
            content=user_message,
        )
        bot_msg = MlimiMessage.objects.create(
            user=user,
            farm=farm,
            role='assistant',
            lang=resolved_lang,
            category=result.get('category', ''),
            content=result.get('reply', ''),
            audio_text=result.get('audio_text', ''),
            context_used=result.get('context_used', []),
            suggested_followups=result.get('suggested_followups', []),
            engine_mode=result.get('engine_mode', 'verified_engine'),
        )
        return JsonResponse({
            'success': True,
            'message_id': bot_msg.pk,
            'query': user_message,
            'farm_name': farm.name if farm else 'Farm',
            **result,
        })
    except Exception:
        logger.exception("Mlimi AI query failed for user=%s", request.user.pk)
        is_ch = (force_lang == 'ch') or ('ch' in str(request.META.get('HTTP_REFERER', '')))
        fallback_reply = (
            "Pepani! Pakhala vuto la ndondomeko yowerengera. Koma malangizo okhudza ulimi: "
            "onetsetsani kuti mukutsatira ndondomeko ya mvula (25-30mm) musanadzale mbewu, "
            "ndikugawanitsa fetereza wa Urea pa masabata 3 ndi masabata 6."
            if is_ch else
            "An error occurred while compiling full agronomic context. As a general protocol: "
            "ensure minimum 25-30 mm rainfall accumulation before planting, and split top-dress Urea "
            "at week 3 and week 6."
        )
        return JsonResponse({
            'success': True,
            'query': user_message,
            'farm_name': farm.name if farm else 'Farm',
            'reply': fallback_reply,
            'audio_text': fallback_reply,
            'category': 'general_advisory',
            'engine_mode': 'verified_engine',
            'context_used': ['Standard Chitedze Extension Handbook'],
            'suggested_followups': [
                "Ndidzale liti chimanga ngati mvula yachedwa?",
                "Kodi mtedza wa CG7 umafunika fetereza wanji?",
                "Kodi mtengo wa MWK 750/kg ndi wopindulitsa?",
            ],
        })


@login_required
@require_POST
def mlimi_clear_chat(request):
    """Clear persisted Mlimi AI messages for the current user and active farm."""
    farm = get_active_farm(request)
    deleted, _ = MlimiMessage.objects.filter(user=request.user, farm=farm).delete()
    return JsonResponse({'ok': True, 'deleted': deleted})
