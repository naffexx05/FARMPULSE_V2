import statistics
from decimal import Decimal
from typing import Dict, Any, List, Optional

from farms.models import Crop, Farm, Planting
from market.models import CropPrice, DailyMarketPrice, InputCost
from climate.models import District, WeatherForecast, WeatherStation
from climate.services import analyze_10yr_and_predict
from .models import InputCostBenchmark, SeasonalInputCost
from .suitability import (
    resolve_district_slug,
    get_district_profile,
    get_crop_suitability,
    calculate_regional_fit_score,
)

INPUT_FIELD_MAP = [
    ('seed', 'seed_cost_mwk_per_ha'),
    ('basal_fert', 'basal_fert_cost_mwk_per_ha'),
    ('top_dress', 'top_dress_cost_mwk_per_ha'),
    ('labour', 'labour_cost_mwk_per_ha'),
    ('herbicide', 'herbicide_cost_mwk_per_ha'),
    ('transport', 'transport_cost_mwk_per_ha'),
]

DROUGHT_ELASTICITY = {'low': 1.35, 'medium': 0.90, 'high': 0.45}


def _get_climate_outlook_for_district(district_slug: str):
    """Fetch 10-year station climate outlook safely for a district slug."""
    try:
        dist_obj = District.objects.filter(slug__iexact=district_slug).first() or District.objects.filter(name__icontains=district_slug).first()
        if not dist_obj:
            return None
        station = WeatherStation.objects.filter(district=dist_obj, is_active=True).first()
        forecasts = list(WeatherForecast.objects.filter(station=station).order_by('target_date')[:14]) if station else []
        outlook = analyze_10yr_and_predict(dist_obj, station, forecasts)
        return outlook if outlook and outlook.get('has_data') else None
    except Exception:
        return None


def _resolve_unified_cost_per_ha(crop: Crop, farm: Farm = None, fallback: Decimal = Decimal('350000.0')):
    """
    Unified Cost Chain:
    1. SeasonalInputCost (farmer overrides, filling missing slots from InputCostBenchmark)
    2. InputCostBenchmark (latest season year)
    3. InputCost (survey sum)
    4. Static fallback
    """
    latest_bm = list(InputCostBenchmark.objects.filter(crop=crop).order_by('-season_year'))
    bm_year = latest_bm[0].season_year if latest_bm else None
    bm_by_cat = {}
    if bm_year is not None:
        for row in latest_bm:
            if row.season_year == bm_year and row.input_category not in bm_by_cat:
                bm_by_cat[row.input_category] = row.benchmark_price_mwk_per_ha

    if farm:
        override = SeasonalInputCost.objects.filter(farm=farm, crop=crop).order_by('-season_year').first()
        if override:
            total = Decimal('0.00')
            overridden_slots = 0
            for cat_key, field_name in INPUT_FIELD_MAP:
                val = getattr(override, field_name, None)
                if val is not None:
                    total += val
                    overridden_slots += 1
                elif cat_key in bm_by_cat:
                    total += bm_by_cat[cat_key]
            if overridden_slots > 0 and total > 0:
                return total, f"Farmer Seasonal Ledger ({override.season_year}, {overridden_slots} custom line item(s))"

    if bm_by_cat:
        bm_total = sum(bm_by_cat.values(), Decimal('0.00'))
        if bm_total > 0:
            return bm_total, f"Input Cost Benchmark ({bm_year}, ADMARC/WFP)"

    db_inputs = list(InputCost.objects.filter(crop=crop))
    if db_inputs:
        total_db_cost = sum((i.cost_per_ha_mwk for i in db_inputs), Decimal('0.00'))
        if total_db_cost > 0:
            return total_db_cost, "Itemized Regional Input Survey (Seed, Fertilizer, Labour)"

    return fallback, "AISAM / Agro-Dealer Baseline Benchmark"


def _resolve_unified_price_per_kg(crop: Crop, district_slug: str, fallback: Decimal = Decimal('500.0')):
    """
    Unified Market Price Chain:
    1. DailyMarketPrice from MarketHub in matching district (prefers farmgate -> wholesale -> retail)
    2. Latest national DailyMarketPrice
    3. CropPrice (prefers matching district, then national)
    4. Static fallback
    """
    dist_obj = District.objects.filter(slug__iexact=district_slug).first() or District.objects.filter(name__icontains=district_slug).first()
    if dist_obj:
        dmp = (
            DailyMarketPrice.objects.select_related('hub')
            .filter(crop=crop, hub__district=dist_obj)
            .order_by('-date')
            .first()
        )
        if dmp:
            for val, tier in (
                (dmp.price_farmgate_mwk, 'Farmgate'),
                (dmp.price_wholesale_mwk, 'Wholesale'),
                (dmp.price_retail_mwk, 'Retail'),
            ):
                if val and val > 0:
                    return val, f"Live Hub Price — {dmp.hub.name} {tier} ({dmp.date})"

    dmp_nat = DailyMarketPrice.objects.select_related('hub').filter(crop=crop).order_by('-date').first()
    if dmp_nat:
        for val, tier in (
            (dmp_nat.price_farmgate_mwk, 'Farmgate'),
            (dmp_nat.price_wholesale_mwk, 'Wholesale'),
            (dmp_nat.price_retail_mwk, 'Retail'),
        ):
            if val and val > 0:
                return val, f"National Hub Price — {dmp_nat.hub.name} {tier} ({dmp_nat.date})"

    latest_dist_cp = None
    if dist_obj:
        latest_dist_cp = CropPrice.objects.filter(
            crop=crop, district=dist_obj, price_farmgate_mwk__isnull=False
        ).order_by('-year', '-month').first()
    latest_cp = latest_dist_cp or CropPrice.objects.filter(
        crop=crop, price_farmgate_mwk__isnull=False
    ).order_by('-year', '-month').first()
    if latest_cp and latest_cp.price_farmgate_mwk:
        scope = latest_cp.district.name if latest_cp.district_id else "National"
        return latest_cp.price_farmgate_mwk, f"AMIS {scope} Farmgate ({latest_cp.year}-{latest_cp.month:02d})"

    return fallback, "AMIS Malawi Market Benchmark"


DEFAULT_BENCHMARKS = {
    'maize': {'yield_ha': Decimal('2200.0'), 'cost_ha': Decimal('480000.0'), 'price_kg': Decimal('400.0')},
    'groundnuts': {'yield_ha': Decimal('1100.0'), 'cost_ha': Decimal('380000.0'), 'price_kg': Decimal('970.0')},
    'soybeans': {'yield_ha': Decimal('1000.0'), 'cost_ha': Decimal('280000.0'), 'price_kg': Decimal('730.0')},
    'common-beans': {'yield_ha': Decimal('850.0'), 'cost_ha': Decimal('320000.0'), 'price_kg': Decimal('1380.0')},
    'cassava': {'yield_ha': Decimal('7500.0'), 'cost_ha': Decimal('220000.0'), 'price_kg': Decimal('290.0')},
    'rice': {'yield_ha': Decimal('2600.0'), 'cost_ha': Decimal('520000.0'), 'price_kg': Decimal('1250.0')},
    'sorghum': {'yield_ha': Decimal('1200.0'), 'cost_ha': Decimal('200000.0'), 'price_kg': Decimal('420.0')},
    'tobacco': {'yield_ha': Decimal('1400.0'), 'cost_ha': Decimal('740000.0'), 'price_kg': Decimal('2750.0')},
}


def get_crop_benchmarks(
    crop: Crop,
    farm: Farm = None,
    district_slug: Optional[str] = None,
    climate_outlook: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Retrieves or derives authoritative baseline benchmarks for a crop:
    - Yield per ha (past actuals or baseline, adjusted by district AEZ, 10-year
      station climate outlook + crop drought tolerance, and farm soil pH)
    - Production cost per ha (SeasonalInputCost -> InputCostBenchmark -> InputCost)
    - Expected selling price per kg (nearest hub DailyMarketPrice -> CropPrice)
    - Agro-Ecological suitability profile and recommended certified seed varieties.
    """
    slug = crop.slug
    resolved_district = resolve_district_slug(farm, district_slug)
    suitability = get_crop_suitability(slug, resolved_district)
    if climate_outlook is None:
        climate_outlook = _get_climate_outlook_for_district(resolved_district)

    defaults = DEFAULT_BENCHMARKS.get(slug, {
        'yield_ha': Decimal('1500.0'),
        'cost_ha': Decimal('350000.0'),
        'price_kg': Decimal('500.0'),
    })

    # 1. Historical Farm Yield (if farmer has logged plantings for this crop)
    yield_source = f"{resolved_district.title()} Agro-Ecological Benchmark (DARS)"
    base_yield = defaults['yield_ha']
    if farm:
        past_plantings = list(Planting.objects.filter(
            season__farm=farm, crop=crop, yield_kg__isnull=False, area_ha__gt=0
        ))
        if past_plantings:
            past_yields = [float(p.yield_kg / p.area_ha) for p in past_plantings if p.area_ha > 0]
            if past_yields:
                base_yield = Decimal(str(round(statistics.mean(past_yields), 1)))
                yield_source = f"Farm History ({len(past_plantings)} observed harvest(s))"

    # Apply District Agro-Ecological Yield Multiplier
    yield_multiplier = float(suitability.get('yield_multiplier', Decimal('1.00')))
    if suitability.get('yield_multiplier', Decimal('1.00')) != Decimal('1.00'):
        delta_pct = int(round((yield_multiplier - 1.0) * 100))
        sign = "+" if delta_pct > 0 else ""
        yield_source += f" [{sign}{delta_pct}% {resolved_district.title()} AEZ Factor]"

    # Apply 10-year Station Climate Outlook × Crop Drought Tolerance
    tol = getattr(crop, 'drought_tolerance', 'medium') or 'medium'
    if climate_outlook and climate_outlook.get('has_data'):
        ds_prob = climate_outlook.get('dry_spell_prob_pct', 0)
        anom = climate_outlook.get('anomaly_pct', 0)
        if ds_prob >= 35 or anom <= -8:
            c_factor = {'low': 0.88, 'medium': 0.94, 'high': 0.99}.get(tol, 0.94)
            yield_multiplier *= c_factor
            yield_source += f" [{int(round((c_factor - 1) * 100))}% 10-yr Dry-Spell Risk ({tol} tolerance)]"
        elif anom >= 8 and ds_prob < 35:
            c_factor = {'low': 1.04, 'medium': 1.04, 'high': 1.02}.get(tol, 1.03)
            yield_multiplier *= c_factor
            yield_source += f" [+{int(round((c_factor - 1) * 100))}% 10-yr Wetting Outlook]"

    # Apply Farm Soil pH Calibration
    if farm and getattr(farm, 'soil_ph', None) is not None:
        ph = float(farm.soil_ph)
        acid_hardy = slug in ('cassava', 'tobacco', 'sorghum')
        severe_low, mild_low = (4.8, 5.2) if acid_hardy else (5.2, 5.6)
        mild_high, severe_high = (7.5, 7.9)
        if ph < severe_low or ph > severe_high:
            yield_multiplier *= 0.90
            yield_source += f" [-10% Soil pH {ph:.1f} stress]"
        elif ph < mild_low or ph > mild_high:
            yield_multiplier *= 0.96
            yield_source += f" [-4% Soil pH {ph:.1f} drift]"

    yield_kg_ha = Decimal(str(round(float(base_yield) * yield_multiplier, 1)))

    # 2. Cost per Hectare (Unified Cost Chain)
    cost_ha, cost_source = _resolve_unified_cost_per_ha(crop, farm, defaults['cost_ha'])

    # 3. Selling Price per kg (Unified Market Price Chain)
    price_kg, price_source = _resolve_unified_price_per_kg(crop, resolved_district, defaults['price_kg'])

    # 4. Break-Even Price per kg = Cost per ha / Yield per ha
    break_even_price = cost_ha / yield_kg_ha if yield_kg_ha > 0 else Decimal('0.00')

    return {
        'crop': crop,
        'yield_kg_ha': yield_kg_ha,
        'yield_source': yield_source,
        'cost_ha_mwk': cost_ha,
        'cost_source': cost_source,
        'price_kg_mwk': price_kg,
        'price_source': price_source,
        'break_even_price_mwk': round(break_even_price, 2),
        'district_slug': resolved_district,
        'regional_suitability': suitability,
        'climate_outlook': climate_outlook,
    }


def calculate_plan_allocations(
    farm: Farm,
    total_land_ha: Decimal,
    seasonal_budget_mwk: Decimal = None,
    available_labour: int = None,
    selected_crops: List[Crop] = None,
    district_slug: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Pure-Python calculation engine that generates 3 alternative planning strategies:
    1. 'balanced': Balanced Portfolio (diversification, food + commercial balance)
    2. 'return_focused': Return-Focused Strategy (prioritizes high-margin cash crops)
    3. 'risk_conscious': Risk-Conscious Strategy (prioritizes food staple security & lower inputs)

    Honest trade-offs and regional agro-ecological suitability are articulated for each option.
    """
    resolved_district = resolve_district_slug(farm, district_slug)
    district_profile = get_district_profile(resolved_district)

    if not selected_crops:
        selected_crops = list(farm.preferred_crops.all())
    if not selected_crops:
        # Fallback to District-recommended mix
        recommended_slugs = district_profile.get('best_crop_mix', ['maize', 'groundnuts'])
        selected_crops = list(Crop.objects.filter(slug__in=recommended_slugs))
        if not selected_crops:
            selected_crops = list(Crop.objects.all()[:2])

    if not selected_crops:
        return None

    climate_outlook = _get_climate_outlook_for_district(resolved_district)
    benchmarks = {c.slug: get_crop_benchmarks(c, farm, resolved_district, climate_outlook=climate_outlook) for c in selected_crops}

    # Identify primary staple (Maize or Cassava or first crop)
    staple_crop = next((c for c in selected_crops if c.slug in ['maize', 'cassava', 'sorghum']), selected_crops[0])
    cash_crops = [c for c in selected_crops if c.slug != staple_crop.slug]
    if not cash_crops:
        cash_crops = [staple_crop]

    strategies_specs = [
        {
            'type': 'balanced',
            'title': 'Balanced Strategy',
            'tagline': 'Optimal trade-off between household food security and commercial cashflow.',
            'tradeoff_label': 'Moderate Risk / Balanced Return',
            'tradeoff_description': 'Allocates ~50% to staple maize and divides the remaining land across nitrogen-fixing legumes, reducing fertilizer vulnerability while creating market surplus.',
            'badge_class': 'fp-badge-low',
            'staple_share': Decimal('0.55') if cash_crops != [staple_crop] else Decimal('1.00'),
        },
        {
            'type': 'return_focused',
            'title': 'Return-Focused Strategy',
            'tagline': 'Maximizes expected net gross margin per hectare through cash crop allocation.',
            'tradeoff_label': 'Higher Commercial Return / Capital Intensive',
            'tradeoff_description': 'Shifts land into high-value legumes or cash crops. Demands higher upfront working capital and increases exposure to wholesale market price volatility.',
            'badge_class': 'fp-badge-medium',
            'staple_share': Decimal('0.35') if cash_crops != [staple_crop] else Decimal('1.00'),
        },
        {
            'type': 'risk_conscious',
            'title': 'Risk-Conscious Strategy',
            'tagline': 'Prioritizes household calorie security, drought tolerance, and lower cash expenditure.',
            'tradeoff_label': 'Defensive / Low Input Risk',
            'tradeoff_description': 'Secures a 12-month family grain reserve first. Requires significantly lower input capital, insulating the farm against mid-season dry spells and cash crunches.',
            'badge_class': 'fp-badge-water',
            'staple_share': Decimal('0.70') if cash_crops != [staple_crop] else Decimal('1.00'),
        },
    ]

    generated_plans = []

    for spec in strategies_specs:
        staple_area = round(total_land_ha * spec['staple_share'], 2)
        remaining_land = total_land_ha - staple_area

        # Distribute remaining land equally among cash crops
        cash_crop_count = len(cash_crops) if cash_crops != [staple_crop] else 0
        cash_area_per_crop = round(remaining_land / cash_crop_count, 2) if cash_crop_count > 0 else Decimal('0.00')

        plan_items = []
        total_plan_cost = Decimal('0.00')
        total_plan_revenue = Decimal('0.00')
        assumptions = []

        # 1. Staple Allocation
        st_bm = benchmarks[staple_crop.slug]
        st_cost = staple_area * st_bm['cost_ha_mwk']
        st_yield_total = staple_area * st_bm['yield_kg_ha']
        st_rev = st_yield_total * st_bm['price_kg_mwk']
        st_margin = st_rev - st_cost
        st_break_even = st_cost / st_yield_total if st_yield_total > 0 else Decimal('0.00')

        total_plan_cost += st_cost
        total_plan_revenue += st_rev

        plan_items.append({
            'crop': staple_crop,
            'area_ha': staple_area,
            'yield_kg_ha': st_bm['yield_kg_ha'],
            'yield_total_kg': round(st_yield_total, 1),
            'cost_ha_mwk': round(st_bm['cost_ha_mwk'], 2),
            'total_cost_mwk': round(st_cost, 2),
            'price_kg_mwk': round(st_bm['price_kg_mwk'], 2),
            'revenue_mwk': round(st_rev, 2),
            'gross_margin_mwk': round(st_margin, 2),
            'break_even_price_mwk': round(st_break_even, 2),
            'is_staple': True,
            'regional_suitability': st_bm.get('regional_suitability', {}),
            'recommended_varieties': st_bm.get('regional_suitability', {}).get('recommended_varieties', 'Standard certified seed'),
        })

        assumptions.append({
            'category': 'price',
            'name': f"{staple_crop.name} Selling Price",
            'value': f"MWK {st_bm['price_kg_mwk']:,.0f}/kg",
            'source': st_bm['price_source'],
        })
        assumptions.append({
            'category': 'yield',
            'name': f"{staple_crop.name} Expected Yield",
            'value': f"{st_bm['yield_kg_ha']:,.0f} kg/ha",
            'source': st_bm['yield_source'],
        })
        assumptions.append({
            'category': 'cost',
            'name': f"{staple_crop.name} Cost / ha",
            'value': f"MWK {st_bm['cost_ha_mwk']:,.0f}/ha",
            'source': st_bm['cost_source'],
        })
        if 'regional_suitability' in st_bm:
            assumptions.append({
                'category': 'agro_ecological',
                'name': f"{staple_crop.name} Regional Fit ({resolved_district.title()})",
                'value': f"{st_bm['regional_suitability']['label']} (Rating: {st_bm['regional_suitability']['score']}/100)",
                'source': f"DARS AEZ Guideline — {st_bm['regional_suitability']['rationale']} Recommended varieties: {st_bm['regional_suitability']['recommended_varieties']}",
            })

        # 2. Cash Crops Allocation
        if cash_crops != [staple_crop]:
            for c in cash_crops:
                c_bm = benchmarks[c.slug]
                c_cost = cash_area_per_crop * c_bm['cost_ha_mwk']
                c_yield_total = cash_area_per_crop * c_bm['yield_kg_ha']
                c_rev = c_yield_total * c_bm['price_kg_mwk']
                c_margin = c_rev - c_cost
                c_break_even = c_cost / c_yield_total if c_yield_total > 0 else Decimal('0.00')

                total_plan_cost += c_cost
                total_plan_revenue += c_rev

                plan_items.append({
                    'crop': c,
                    'area_ha': cash_area_per_crop,
                    'yield_kg_ha': c_bm['yield_kg_ha'],
                    'yield_total_kg': round(c_yield_total, 1),
                    'cost_ha_mwk': round(c_bm['cost_ha_mwk'], 2),
                    'total_cost_mwk': round(c_cost, 2),
                    'price_kg_mwk': round(c_bm['price_kg_mwk'], 2),
                    'revenue_mwk': round(c_rev, 2),
                    'gross_margin_mwk': round(c_margin, 2),
                    'break_even_price_mwk': round(c_break_even, 2),
                    'is_staple': False,
                    'regional_suitability': c_bm.get('regional_suitability', {}),
                    'recommended_varieties': c_bm.get('regional_suitability', {}).get('recommended_varieties', 'Standard certified seed'),
                })

                assumptions.append({
                    'category': 'price',
                    'name': f"{c.name} Selling Price",
                    'value': f"MWK {c_bm['price_kg_mwk']:,.0f}/kg",
                    'source': c_bm['price_source'],
                })
                assumptions.append({
                    'category': 'cost',
                    'name': f"{c.name} Cost / ha",
                    'value': f"MWK {c_bm['cost_ha_mwk']:,.0f}/ha",
                    'source': c_bm['cost_source'],
                })
                if 'regional_suitability' in c_bm:
                    assumptions.append({
                        'category': 'agro_ecological',
                        'name': f"{c.name} Regional Fit ({resolved_district.title()})",
                        'value': f"{c_bm['regional_suitability']['label']} (Rating: {c_bm['regional_suitability']['score']}/100)",
                        'source': f"DARS AEZ Guideline — {c_bm['regional_suitability']['rationale']} Recommended varieties: {c_bm['regional_suitability']['recommended_varieties']}",
                    })

        total_margin = total_plan_revenue - total_plan_cost

        # Calculate Regional Fit Score for this portfolio
        allocated_items = [{'slug': i['crop'].slug, 'name': i['crop'].name, 'area_ha': i['area_ha']} for i in plan_items]
        fit_assessment = calculate_regional_fit_score(allocated_items, resolved_district)

        # 10-Year Station Climate Outlook assumption
        if climate_outlook and climate_outlook.get('has_data'):
            assumptions.append({
                'category': 'climate',
                'name': f"10-Yr Station Outlook ({climate_outlook['station_name']})",
                'value': f"{climate_outlook['predicted_annual_mm']:.0f} mm ({climate_outlook['anomaly_pct']:+.1f}%), {climate_outlook['dry_spell_prob_pct']}% dry-spell risk",
                'source': f"Station {climate_outlook['years_start']}–{climate_outlook['years_end']} archive ({climate_outlook['trend_label']})",
            })

        # Budget Check
        budget_warning = None
        if seasonal_budget_mwk is not None and total_plan_cost > seasonal_budget_mwk:
            deficit = total_plan_cost - seasonal_budget_mwk
            budget_warning = f"Required capital exceeds available seasonal budget by MWK {deficit:,.0f}."

        generated_plans.append({
            'strategy_type': spec['type'],
            'title': spec['title'],
            'tagline': spec['tagline'],
            'tradeoff_label': spec['tradeoff_label'],
            'tradeoff_description': spec['tradeoff_description'],
            'badge_class': spec['badge_class'],
            'total_land_ha': total_land_ha,
            'total_cost_mwk': round(total_plan_cost, 2),
            'total_revenue_mwk': round(total_plan_revenue, 2),
            'total_margin_mwk': round(total_margin, 2),
            'budget_warning': budget_warning,
            'regional_fit_score': fit_assessment['score'],
            'regional_verdict': fit_assessment['verdict'],
            'regional_warnings': fit_assessment['warnings'],
            'items': plan_items,
            'assumptions': assumptions,
        })

    return {
        'plans': generated_plans,
        'farm': farm,
        'total_land_ha': total_land_ha,
        'seasonal_budget_mwk': seasonal_budget_mwk,
        'available_labour': available_labour,
        'selected_crops': selected_crops,
        'district_slug': resolved_district,
        'district_profile': district_profile,
        'climate_outlook': climate_outlook,
    }


def simulate_game_shocks(
    baseline_plan: Dict[str, Any],
    rainfall_delta_pct: float = 0.0,
    temp_delta_c: float = 0.0,
    price_delta_pct: float = 0.0,
    input_cost_delta_pct: float = 0.0,
) -> Dict[str, Any]:
    """
    Game Engine Simulation:
    Applies real-time climate, market, and agronomic shocks to a crop plan.
    Calculates Resilience Score (Health Bar 0-100), Profit/Loss Coin Meter,
    Food Security coverage, and Season Performance Grade (A+ to F).
    """
    sim_items = []
    total_sim_cost = Decimal('0.00')
    total_sim_rev = Decimal('0.00')

    # Agronomic response curves:
    # - Rainfall: Maize is highly sensitive (-1.2x elasticity on deficit); Legumes moderately sensitive (-0.8x)
    # - Temperature: antesis heat stress penalty if temp_delta > 1.5°C
    heat_penalty = max(0.0, (temp_delta_c - 1.2) * 0.08)  # up to 16% yield drop if +3.0°C

    for item in baseline_plan['items']:
        crop_slug = item['crop'].slug

        # 1. Yield Shock (driven by Crop.drought_tolerance)
        tol = getattr(item['crop'], 'drought_tolerance', None)
        if rainfall_delta_pct < 0:
            if tol in DROUGHT_ELASTICITY:
                rain_elasticity = DROUGHT_ELASTICITY[tol]
            else:
                rain_elasticity = 1.25 if crop_slug == 'maize' else (0.75 if crop_slug in ['groundnuts', 'soybeans'] else 0.4)
            yield_multiplier = 1.0 + ((rainfall_delta_pct / 100.0) * rain_elasticity) - heat_penalty
        else:
            # Positive rain has diminishing returns
            yield_multiplier = 1.0 + min(0.20, (rainfall_delta_pct / 100.0) * 0.5) - heat_penalty

        yield_multiplier = max(0.25, yield_multiplier)  # crop doesn't drop below 25% minimum salvage
        sim_yield_ha = Decimal(str(round(float(item['yield_kg_ha']) * yield_multiplier, 1)))
        sim_yield_total = Decimal(str(round(float(item['area_ha']) * float(sim_yield_ha), 1)))

        # 2. Cost Shock (Input and fertilizer price adjustments)
        cost_multiplier = max(0.6, 1.0 + (input_cost_delta_pct / 100.0))
        sim_total_cost = Decimal(str(round(float(item['total_cost_mwk']) * cost_multiplier, 2)))

        # 3. Market Price Shock
        # If national drought occurs (rainfall_delta < -15%), staple grain prices naturally spike (+15-25%)
        market_drought_spike = 0.18 if (rainfall_delta_pct <= -20 and crop_slug == 'maize') else 0.0
        effective_price_change = (price_delta_pct / 100.0) + market_drought_spike
        price_multiplier = max(0.4, 1.0 + effective_price_change)

        sim_price_kg = Decimal(str(round(float(item['price_kg_mwk']) * price_multiplier, 2)))
        sim_rev = Decimal(str(round(float(sim_yield_total) * float(sim_price_kg), 2)))
        sim_margin = sim_rev - sim_total_cost

        # New break-even point under shock
        sim_break_even = sim_total_cost / sim_yield_total if sim_yield_total > 0 else Decimal('0.00')

        total_sim_cost += sim_total_cost
        total_sim_rev += sim_rev

        sim_items.append({
            'crop_name': item['crop'].name,
            'crop_slug': crop_slug,
            'area_ha': float(item['area_ha']),
            'orig_margin': float(item['gross_margin_mwk']),
            'sim_yield_total_kg': float(sim_yield_total),
            'sim_total_cost_mwk': float(sim_total_cost),
            'sim_revenue_mwk': float(sim_rev),
            'sim_margin_mwk': float(sim_margin),
            'margin_delta_mwk': float(sim_margin - item['gross_margin_mwk']),
            'sim_break_even_mwk': float(round(sim_break_even, 2)),
            'status': 'Thriving' if sim_margin > 0 else 'Loss-Making',
        })

    total_sim_margin = total_sim_rev - total_sim_cost
    orig_total_margin = Decimal(str(baseline_plan['total_margin_mwk']))
    delta_margin = total_sim_margin - orig_total_margin

    # 4. Game Mechanics: Resilience Score & Grade
    # Resilience starts at 75, adjusted by profit retention and food security
    ratio = float(total_sim_margin / orig_total_margin) if orig_total_margin > 0 else 0.5
    resilience_score = int(max(5, min(100, round(50 + (ratio * 40)))))

    if resilience_score >= 85 and total_sim_margin > 0:
        grade = 'A+'
        health_status = 'Thriving & Resilient'
        health_color = 'bg-leaf'
    elif resilience_score >= 70 and total_sim_margin > 0:
        grade = 'A'
        health_status = 'Solid Harvest'
        health_color = 'bg-leaf'
    elif resilience_score >= 50:
        grade = 'B'
        health_status = 'Weather Strained'
        health_color = 'bg-risk-medium'
    elif resilience_score >= 30:
        grade = 'C'
        health_status = 'Vulnerable'
        health_color = 'bg-risk-high'
    else:
        grade = 'F'
        health_status = 'Severe Crop Failure'
        health_color = 'bg-risk-high'

    # Food Security calculation (Family requirement: ~1,200 kg maize for family of 5)
    maize_harvested = next((item['sim_yield_total_kg'] for item in sim_items if item['crop_slug'] == 'maize'), 0.0)
    food_security_pct = min(100, int(round((maize_harvested / 1200.0) * 100))) if maize_harvested else 100

    # Game Commentary reaction
    if delta_margin >= 0:
        commentary = "Superb outcome! Favourable conditions boosted your harvest and market margins."
    elif total_sim_margin > 0:
        commentary = "Weather shock absorbed! While profits softened, your crop diversification kept farm cashflow in the green."
    else:
        commentary = "Alert: Under this extreme shock, farm production costs exceed harvest sales. Consider adjusting crop allocations or adding irrigation."

    return {
        'sim_items': sim_items,
        'total_sim_cost': float(total_sim_cost),
        'total_sim_rev': float(total_sim_rev),
        'total_sim_margin': float(total_sim_margin),
        'delta_margin': float(delta_margin),
        'resilience_score': resilience_score,
        'grade': grade,
        'health_status': health_status,
        'health_color': health_color,
        'food_security_pct': food_security_pct,
        'commentary': commentary,
        'shocks_applied': {
            'rainfall_delta_pct': rainfall_delta_pct,
            'temp_delta_c': temp_delta_c,
            'price_delta_pct': price_delta_pct,
            'input_cost_delta_pct': input_cost_delta_pct,
        }
    }
