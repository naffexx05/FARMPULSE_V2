import json
import secrets
from decimal import Decimal, InvalidOperation
from datetime import date
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.db.models import Q

from .forms import UserAccountForm, UserProfileForm
from .models import AdvisoryAlert, UserProfile, get_user_profile
from .security import csv_safe
from farms.models import Crop, Farm, Season, Planting
from farms.services import get_active_farm
from climate.models import District, ClimateRecord
from climate.risk import calculate_climate_risks
from market.models import CropPrice, InputCost
from planner.models import Plan, PlanItem


def home(request):
    """
    Module 8 — Agricultural Intelligence Dashboard & Overview (Visual Centrepiece).
    Data-backed integration connecting farm status, climate risks, recent performance,
    saved plans, and seasonal agro-climatic outlooks.
    """
    if not request.user.is_authenticated:
        from django.db.models import Sum
        total_farmers_live = User.objects.filter(is_staff=False).count()
        total_ha_live = Farm.objects.aggregate(Sum('total_land_ha'))['total_land_ha__sum'] or Decimal('0.00')
        return render(request, 'landing.html', {
            'demo_mode': settings.DEMO_MODE,
            'live_farmer_count': total_farmers_live,
            'live_total_ha': total_ha_live,
        })

    # User Profile
    profile = get_user_profile(request.user)

    # If administrator/DADO/extension officer logs in, guide them to their operations portal by default
    if (request.user.is_staff or request.user.is_superuser or profile.role in ['admin', 'extension_officer']) and request.GET.get('view_as') != 'farmer':
        return redirect('admin_portal')

    farm = get_active_farm(request, prefetch_crops=True)

    # 1. Location & District (prefer normalized FK, fall back to text match)
    district_obj = farm.district if (farm and farm.district_id) else None
    if not district_obj and farm and farm.location_description:
        district_obj = District.objects.filter(name__icontains=farm.location_description.split(',')[0].strip()).first()
    if not district_obj:
        district_obj = profile.district if profile.district_id else (
            District.objects.filter(name__icontains=profile.preferred_district).first() or District.objects.first()
        )

    # 2. Climate Risk Overview
    climate_risks = calculate_climate_risks(district_obj) if district_obj else {
        'rainfall_risk': {'level': 'Insufficient Data', 'badge': 'gray', 'detail': 'No district records'},
        'heat_risk': {'level': 'Insufficient Data', 'badge': 'gray', 'detail': 'No district records'},
        'dry_spell_risk': {'level': 'Insufficient Data', 'badge': 'gray', 'detail': 'No district records'},
        'historical_years': 0,
    }

    # 3. Active & Recent Seasons
    seasons = Season.objects.filter(farm=farm).order_by('-start_date') if farm else []
    current_season = seasons.first() if seasons else None
    
    # 4. Recent Farm Performance (observed metrics from last season)
    recent_plantings = list(current_season.plantings.select_related('crop').all()) if current_season else []
    recent_area = sum(p.area_ha for p in recent_plantings)
    recent_cost = sum(p.production_cost_mwk or Decimal('0') for p in recent_plantings)
    recent_rev = sum(p.revenue_mwk or Decimal('0') for p in recent_plantings)
    recent_margin = sum(p.gross_margin_mwk or Decimal('0') for p in recent_plantings if p.gross_margin_mwk is not None)
    recent_yield = sum(p.yield_kg or Decimal('0') for p in recent_plantings)

    # 5. Saved Plans
    plans_qs = Plan.objects.filter(farm=farm).prefetch_related('items__crop').order_by('-created_at') if farm else Plan.objects.none()
    active_plan = plans_qs.filter(status='active').first() or plans_qs.first()
    saved_plans = list(plans_qs[:4])

    # 6. Seasonal Climate Summary Chart Data (Rainfall, Temp, Heat)
    chart_months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    rainfall_series = [0] * 12
    temp_max_series = [0] * 12
    temp_min_series = [0] * 12
    heat_days_series = [0] * 12

    if district_obj:
        # Get latest available calendar year records (e.g. 2024 or 2023)
        latest_record = ClimateRecord.objects.filter(district=district_obj).order_by('-year', '-month').first()
        chart_year = latest_record.year if latest_record else 2024
        records = ClimateRecord.objects.filter(district=district_obj, year=chart_year).order_by('month')
        for r in records:
            idx = r.month - 1
            if 0 <= idx < 12:
                rainfall_series[idx] = float(r.rainfall_mm)
                temp_max_series[idx] = float(r.temp_max_c)
                temp_min_series[idx] = float(r.temp_min_c)
                heat_days_series[idx] = int(r.heat_wave_days)
    else:
        chart_year = 2024

    # 7. Crop Plan Comparison / Active Portfolio
    plan_items = list(active_plan.items.select_related('crop').all()) if active_plan else []

    # Dynamic time-of-day greeting (Africa/Blantyre local time)
    current_hour = timezone.localtime().hour
    if 5 <= current_hour < 12:
        greeting = "Good morning"
    elif 12 <= current_hour < 17:
        greeting = "Good afternoon"
    else:
        greeting = "Good evening"

    context = {
        'greeting': greeting,
        'farm': farm,
        'profile': profile,
        'district': district_obj,
        'climate_risks': climate_risks,
        'current_season': current_season,
        'recent_perf': {
            'area': recent_area,
            'cost': recent_cost,
            'revenue': recent_rev,
            'margin': recent_margin,
            'yield': recent_yield,
            'plantings_count': len(recent_plantings),
        },
        'saved_plans': saved_plans,
        'active_plan': active_plan,
        'plan_items': plan_items,
        'chart_data_json': json.dumps({
            'months': chart_months,
            'year': chart_year,
            'rainfall': rainfall_series,
            'temp_max': temp_max_series,
            'temp_min': temp_min_series,
            'heat_days': heat_days_series,
        }),
        'active_nav': 'overview',
    }
    return render(request, 'home.html', context)


def design_preview(request):
    """Developer preview for FarmPulse design tokens (DEBUG or staff only)."""
    if not settings.DEBUG and not (request.user.is_authenticated and request.user.is_staff):
        raise Http404
    return render(request, 'design_preview.html', {'active_nav': 'design_preview'})


@login_required
def settings_index(request):
    """
    Module 9 — User Profile, Agronomic Units, and Data Privacy Management.
    """
    profile = get_user_profile(request.user)
    tab = request.GET.get('tab', 'profile')

    farm = get_active_farm(request)
    seasons_count = Season.objects.filter(farm=farm).count() if farm else 0
    plantings_count = Planting.objects.filter(season__farm=farm).count() if farm else 0
    plans_count = Plan.objects.filter(farm=farm).count() if farm else 0

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'profile':
            account_form = UserAccountForm(request.POST, instance=request.user)
            profile_form = UserProfileForm(request.POST, instance=profile)
            if account_form.is_valid() and profile_form.is_valid():
                account_form.save()
                profile_form.save()
                messages.success(request, "Profile and preferences updated successfully.")
                return redirect('settings_index')
        elif action == 'units':
            profile_form = UserProfileForm(request.POST, instance=profile)
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, "Agronomic units saved.")
                return redirect('/settings/?tab=units')
    else:
        account_form = UserAccountForm(instance=request.user)
        profile_form = UserProfileForm(instance=profile)

    return render(request, 'settings/index.html', {
        'profile': profile,
        'account_form': account_form,
        'profile_form': profile_form,
        'tab': tab,
        'stats': {
            'farms': 1 if farm else 0,
            'seasons': seasons_count,
            'plantings': plantings_count,
            'plans': plans_count,
        },
        'active_nav': 'settings',
    })


@login_required
def export_user_data(request):
    """
    Module 9.3 — Data Export (JSON).
    Produces a complete, portable archive of the user's farm data.
    """
    farm = get_active_farm(request)
    data = {
        'exported_at': timezone.now().isoformat(),
        'user': {
            'username': request.user.username,
            'email': request.user.email,
            'first_name': request.user.first_name,
            'last_name': request.user.last_name,
        },
        'farm': None,
        'seasons': [],
        'plans': [],
    }

    if farm:
        data['farm'] = {
            'name': farm.name,
            'location_description': farm.location_description,
            'total_land_ha': str(farm.total_land_ha),
            'cultivated_land_ha': str(farm.cultivated_land_ha) if farm.cultivated_land_ha else None,
            'irrigation_type': farm.irrigation_type,
            'soil_type': farm.soil_type,
            'seasonal_budget_mwk': str(farm.seasonal_budget_mwk) if farm.seasonal_budget_mwk else None,
            'available_labour_persons': farm.available_labour_persons,
        }

        for s in farm.seasons.all():
            season_data = {
                'name': s.name,
                'start_date': str(s.start_date),
                'end_date': str(s.end_date),
                'notes': s.notes,
                'plantings': [
                    {
                        'crop': p.crop.name,
                        'area_ha': str(p.area_ha),
                        'yield_kg': str(p.yield_kg) if p.yield_kg else None,
                        'production_cost_mwk': str(p.production_cost_mwk) if p.production_cost_mwk else None,
                        'revenue_mwk': str(p.revenue_mwk) if p.revenue_mwk else None,
                        'notes': p.notes,
                    }
                    for p in s.plantings.all()
                ],
            }
            if hasattr(s, 'review') and s.review:
                season_data['review'] = {
                    'overall_satisfaction': s.review.overall_satisfaction,
                    'lessons_learned': s.review.lessons_learned,
                    'weather_assessment': s.review.weather_assessment,
                    'market_assessment': s.review.market_assessment,
                }
            data['seasons'].append(season_data)

        for pl in farm.plans.all():
            data['plans'].append({
                'name': pl.name,
                'strategy': pl.strategy_type,
                'total_land_ha': str(pl.total_land_ha),
                'total_expected_cost_mwk': str(pl.total_expected_cost_mwk),
                'total_expected_revenue_mwk': str(pl.total_expected_revenue_mwk),
                'total_expected_margin_mwk': str(pl.total_expected_margin_mwk),
                'items': [
                    {
                        'crop': it.crop.name,
                        'area_ha': str(it.area_ha),
                        'expected_yield_kg_total': str(it.expected_yield_kg_total),
                        'expected_total_cost_mwk': str(it.expected_total_cost_mwk),
                        'expected_revenue_mwk': str(it.expected_revenue_mwk),
                        'expected_gross_margin_mwk': str(it.expected_gross_margin_mwk),
                        'break_even_price_mwk_per_kg': str(it.break_even_price_mwk_per_kg),
                    }
                    for it in pl.items.all()
                ],
            })

    safe_user = slugify(request.user.username) or 'user'
    filename = f"farmpulse_backup_{safe_user}_{timezone.now().strftime('%Y%m%d')}.json"
    response = HttpResponse(json.dumps(data, indent=2), content_type='application/json')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
def search_global(request):
    """
    Module 10.4 — Global Unified Search across crops, saved plans, plantings, and districts.
    """
    query = request.GET.get('q', '').strip()
    farm = get_active_farm(request)

    results = {
        'query': query,
        'crops': [],
        'plans': [],
        'plantings': [],
        'districts': [],
    }

    if query and len(query) >= 2:
        # Crops
        results['crops'] = list(Crop.objects.filter(
            Q(name__icontains=query) | Q(scientific_name__icontains=query) | Q(category__icontains=query)
        )[:6])

        # Plans
        if farm:
            results['plans'] = list(Plan.objects.filter(
                farm=farm,
                name__icontains=query
            )[:6])

            # Plantings
            results['plantings'] = list(Planting.objects.filter(
                season__farm=farm
            ).filter(
                Q(crop__name__icontains=query) | Q(notes__icontains=query) | Q(season__name__icontains=query)
            ).select_related('crop', 'season')[:6])

        # Districts
        results['districts'] = list(District.objects.filter(name__icontains=query)[:4])

    total_count = (
        len(results['crops']) +
        len(results['plans']) +
        len(results['plantings']) +
        len(results['districts'])
    )

    return render(request, 'search_results.html', {
        'query': query,
        'results': results,
        'total_count': total_count,
        'active_nav': 'search',
    })


@login_required
def admin_portal(request):
    """
    Executive & Extension Officer Governance Center.
    Provides District Agricultural Development Officers (DADOs) and platform
    administrators with real-time aggregate intelligence across all farmers in Malawi.
    """
    from django.db.models import Sum, Avg, Count
    from innovation.models import SatelliteParcel, ParametricInsurancePolicy

    profile = get_user_profile(request.user)
    if not profile.is_extension_or_admin:
        messages.error(request, "Access restricted to District Extension Officers (DADOs) and administrators.")
        return redirect('home')

    if request.method == 'POST' and 'action' in request.POST:
        action = request.POST.get('action')
        if action == 'broadcast_alert':
            target_district = (request.POST.get('district') or 'All Districts').strip()[:80]
            alert_type = (request.POST.get('alert_type') or 'Weather Warning').strip()[:60]
            broadcast_msg = (request.POST.get('message') or f"Official {alert_type} issued for {target_district}. Check FarmPulse climate & market bulletins.").strip()[:1000]
            farmer_qs = User.objects.filter(is_staff=False)
            if target_district != 'All Districts':
                farmer_qs = farmer_qs.filter(profile__preferred_district=target_district)
            recipient_count = farmer_qs.count()
            AdvisoryAlert.objects.create(
                recipient=None,
                target_district=target_district,
                alert_type=alert_type,
                channel='both',
                message=broadcast_msg,
                recipient_count=recipient_count,
                created_by=request.user,
            )
            messages.success(
                request,
                f"Official {alert_type} SMS broadcast logged & dispatched to {recipient_count} registered farmers in {target_district} (queued in farmer notification bells)."
            )
            return redirect('admin_portal')

        elif action == 'create_farmer':
            username = (request.POST.get('username') or '').strip().lower()
            first_name = (request.POST.get('first_name') or '').strip()
            last_name = (request.POST.get('last_name') or '').strip()
            phone = (request.POST.get('phone_number') or '').strip()
            district_name = (request.POST.get('district_name') or 'Lilongwe').strip()
            gender = request.POST.get('gender', '')
            age_group = request.POST.get('age_group', '')
            farm_name = (request.POST.get('farm_name') or f"{first_name}'s Farm").strip()
            land_raw = request.POST.get('total_land_ha') or '1.50'
            soil_type = request.POST.get('soil_type', 'loam')
            irrigation_type = request.POST.get('irrigation_type', 'rainfed')

            if not username:
                messages.error(request, "Username is required to register a farmer.")
                return redirect('admin_portal')
            if User.objects.filter(username__iexact=username).exists():
                messages.error(request, f"Username '{username}' is already taken.")
                return redirect('admin_portal')

            valid_soils = {c[0] for c in Farm.SOIL_CHOICES}
            valid_irrig = {c[0] for c in Farm.IRRIGATION_CHOICES}
            valid_genders = {c[0] for c in UserProfile.GENDER_CHOICES} | {''}
            valid_ages = {c[0] for c in UserProfile.AGE_GROUP_CHOICES} | {''}
            if soil_type not in valid_soils:
                soil_type = 'loam'
            if irrigation_type not in valid_irrig:
                irrigation_type = 'rainfed'
            if gender not in valid_genders:
                gender = ''
            if age_group not in valid_ages:
                age_group = ''

            try:
                land_ha = max(Decimal('0.10'), min(Decimal('5000.00'), Decimal(str(land_raw))))
            except (InvalidOperation, ValueError):
                land_ha = Decimal('1.50')

            temp_password = secrets.token_urlsafe(12)
            new_user = User.objects.create_user(
                username=username,
                password=temp_password,
                first_name=first_name[:150],
                last_name=last_name[:150],
            )
            dist_obj = District.objects.filter(name__icontains=district_name).first()
            prof = get_user_profile(new_user)
            prof.role = 'farmer'
            prof.phone_number = phone[:30]
            prof.preferred_district = dist_obj.name if dist_obj else district_name[:80]
            prof.district = dist_obj
            prof.gender = gender
            prof.age_group = age_group
            prof.receive_sms_alerts = bool(phone)
            prof.save()

            Farm.objects.create(
                owner=new_user,
                name=farm_name[:120],
                district=dist_obj,
                location_description=f"{dist_obj.name if dist_obj else district_name[:80]} District",
                total_land_ha=land_ha,
                soil_type=soil_type,
                irrigation_type=irrigation_type,
            )
            messages.success(
                request,
                f"Farmer '{new_user.get_full_name() or username}' onboarded with {farm_name} ({land_ha} ha). "
                f"One-time temporary password: {temp_password} (ask farmer to change it immediately)."
            )
            return redirect('admin_portal')

        elif action == 'edit_farmer':
            farm_id = request.POST.get('farm_id')
            try:
                farm_pk = int(farm_id)
            except (TypeError, ValueError):
                messages.error(request, "Invalid farmer record identifier.")
                return redirect('admin_portal')
            farm_obj = Farm.objects.select_related('owner').filter(pk=farm_pk).first()
            if not farm_obj:
                messages.error(request, "Farmer record not found.")
                return redirect('admin_portal')

            farmer_user = farm_obj.owner
            farmer_user.first_name = (request.POST.get('first_name') or '').strip()[:150]
            farmer_user.last_name = (request.POST.get('last_name') or '').strip()[:150]
            farmer_user.save(update_fields=['first_name', 'last_name'])

            district_name = (request.POST.get('district_name') or 'Lilongwe').strip()[:80]
            dist_obj = District.objects.filter(name__icontains=district_name).first()

            gender = request.POST.get('gender', '')
            age_group = request.POST.get('age_group', '')
            valid_genders = {c[0] for c in UserProfile.GENDER_CHOICES} | {''}
            valid_ages = {c[0] for c in UserProfile.AGE_GROUP_CHOICES} | {''}
            valid_soils = {c[0] for c in Farm.SOIL_CHOICES}
            valid_irrig = {c[0] for c in Farm.IRRIGATION_CHOICES}

            prof = get_user_profile(farmer_user)
            prof.phone_number = (request.POST.get('phone_number') or '').strip()[:30]
            prof.preferred_district = dist_obj.name if dist_obj else district_name
            prof.district = dist_obj
            if gender in valid_genders:
                prof.gender = gender
            if age_group in valid_ages:
                prof.age_group = age_group
            prof.save()

            farm_obj.name = (request.POST.get('farm_name') or farm_obj.name).strip()[:120]
            try:
                farm_obj.total_land_ha = max(
                    Decimal('0.10'),
                    min(Decimal('5000.00'), Decimal(str(request.POST.get('total_land_ha') or farm_obj.total_land_ha))),
                )
            except (InvalidOperation, ValueError):
                pass
            farm_obj.district = dist_obj
            farm_obj.location_description = f"{dist_obj.name if dist_obj else district_name} District"
            soil_in = request.POST.get('soil_type', farm_obj.soil_type)
            irrig_in = request.POST.get('irrigation_type', farm_obj.irrigation_type)
            if soil_in in valid_soils:
                farm_obj.soil_type = soil_in
            if irrig_in in valid_irrig:
                farm_obj.irrigation_type = irrig_in
            farm_obj.save()

            messages.success(request, f"Updated profile and farm details for {farmer_user.get_full_name() or farmer_user.username}.")
            return redirect('admin_portal')

        elif action == 'toggle_farmer_status':
            try:
                user_pk = int(request.POST.get('user_id'))
            except (TypeError, ValueError):
                messages.error(request, "Invalid farmer account identifier.")
                return redirect('admin_portal')
            target_user = User.objects.filter(pk=user_pk, is_staff=False).first()
            if target_user:
                target_user.is_active = not target_user.is_active
                target_user.save(update_fields=['is_active'])
                state = "activated" if target_user.is_active else "suspended"
                messages.success(request, f"Account for {target_user.get_full_name() or target_user.username} has been {state}.")
            return redirect('admin_portal')

        elif action == 'send_farmer_sms':
            try:
                user_pk = int(request.POST.get('user_id'))
            except (TypeError, ValueError):
                messages.error(request, "Invalid farmer account identifier.")
                return redirect('admin_portal')
            target_user = User.objects.filter(pk=user_pk).first()
            msg_text = (request.POST.get('message') or '').strip()
            if target_user and msg_text:
                prof = getattr(target_user, 'profile', None)
                phone = prof.phone_number if prof and prof.phone_number else 'registered mobile'
                district_label = (prof.preferred_district if prof and prof.preferred_district else 'All Districts')[:80]
                AdvisoryAlert.objects.create(
                    recipient=target_user,
                    target_district=district_label,
                    alert_type='Direct DADO Advisory',
                    channel='both',
                    message=msg_text[:1000],
                    recipient_count=1,
                    created_by=request.user,
                )
                messages.success(request, f"Direct advisory logged & sent to {target_user.get_full_name() or target_user.username} ({phone}) and added to their notification bell.")
            else:
                messages.error(request, "Please enter a message to send.")
            return redirect('admin_portal')

    # Aggregate metrics
    non_staff_users = User.objects.filter(is_staff=False)
    total_farmers = non_staff_users.count()
    profiles_qs = UserProfile.objects.filter(user__is_staff=False)
    female_count = profiles_qs.filter(gender='female').count()
    youth_count = profiles_qs.filter(age_group='youth_15_29').count()
    gender_recorded_count = profiles_qs.exclude(gender='').count()
    age_recorded_count = profiles_qs.exclude(age_group='').count()
    female_pct = round((female_count / gender_recorded_count) * 100) if gender_recorded_count else 0
    youth_pct = round((youth_count / age_recorded_count) * 100) if age_recorded_count else 0

    farms = (
        Farm.objects.select_related('owner', 'owner__profile', 'district')
        .prefetch_related('preferred_crops', 'satellite_parcels', 'insurance_policies')
        .annotate(seasons_count=Count('seasons', distinct=True))
    )
    total_farms = farms.count()
    total_land_ha = farms.aggregate(Sum('total_land_ha'))['total_land_ha__sum'] or Decimal('0.00')
    total_plantings = Planting.objects.count()
    total_cost = Planting.objects.aggregate(Sum('production_cost_mwk'))['production_cost_mwk__sum'] or Decimal('0.00')
    total_revenue = Planting.objects.aggregate(Sum('revenue_mwk'))['revenue_mwk__sum'] or Decimal('0.00')
    total_net_margin = total_revenue - total_cost

    # Satellite and Insurance exposure
    total_parcels = SatelliteParcel.objects.count()
    avg_ndvi = SatelliteParcel.objects.aggregate(Avg('mean_ndvi'))['mean_ndvi__avg'] or Decimal('0.00')
    policies = ParametricInsurancePolicy.objects.select_related('farm', 'crop')
    total_policies = policies.count()
    total_sum_insured = policies.aggregate(Sum('sum_insured_mwk'))['sum_insured_mwk__sum'] or Decimal('0.00')
    total_payouts = policies.aggregate(Sum('payout_mwk'))['payout_mwk__sum'] or Decimal('0.00')
    triggered_policies_count = policies.filter(status='triggered').count()

    db_districts = list(District.objects.all().order_by('name'))
    districts_list = [d.name for d in db_districts] or [
        'Mzuzu', 'Lilongwe', 'Kasungu', 'Karonga', 'Rumphi',
        'Dedza', 'Salima', 'Balaka', 'Thyolo', 'Zomba', 'Mchinji', 'Mzimba'
    ]

    active_district_names = set()
    farmers_data = []
    for f in farms.order_by('name'):
        prof = getattr(f.owner, 'profile', None)
        parcels_list = list(f.satellite_parcels.all())
        policies_list = list(f.insurance_policies.all())
        latest_parcel = parcels_list[0] if parcels_list else None
        latest_policy = policies_list[0] if policies_list else None
        dist_name = f.district.name if f.district_id else (prof.preferred_district if prof else 'Malawi')
        if dist_name and dist_name != 'Malawi':
            active_district_names.add(dist_name)
        region_code = f.district.region if f.district_id else ''
        farmers_data.append({
            'user': f.owner,
            'farm': f,
            'district': dist_name,
            'region': region_code,
            'phone': prof.phone_number if prof else '—',
            'gender': prof.gender if prof else '',
            'age_group': prof.age_group if prof else '',
            'crops': list(f.preferred_crops.all()),
            'seasons_count': f.seasons_count,
            'ndvi': latest_parcel.mean_ndvi if latest_parcel else None,
            'stress': latest_parcel.stress_level if latest_parcel else 'optimal',
            'policy_number': latest_policy.policy_number if latest_policy else None,
            'policy_status': latest_policy.status if latest_policy else None,
            'sum_insured': latest_policy.sum_insured_mwk if latest_policy else None,
        })
    active_districts_count = len(active_district_names) or len(db_districts)

    if request.GET.get('export') == 'csv':
        import csv
        from django.http import HttpResponse
        resp = HttpResponse(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="farmpulse_smallholder_registry.csv"'
        writer = csv.writer(resp)
        writer.writerow(['Username', 'Full Name', 'Status', 'District', 'Phone', 'Gender', 'Age Group', 'Farm Name', 'Land (ha)', 'Soil', 'Irrigation', 'NDVI', 'Insurance Status'])
        for row in farmers_data:
            writer.writerow([
                csv_safe(row['user'].username),
                csv_safe(row['user'].get_full_name() or row['user'].username),
                'Active' if row['user'].is_active else 'Suspended',
                csv_safe(row['district']),
                csv_safe(row['phone']),
                csv_safe(row['gender'] or '—'),
                csv_safe(row['age_group'] or '—'),
                csv_safe(row['farm'].name),
                row['farm'].total_land_ha,
                csv_safe(row['farm'].soil_type),
                csv_safe(row['farm'].irrigation_type),
                row['ndvi'] or '—',
                csv_safe(row['policy_status'] or 'Uninsured'),
            ])
        return resp

    raw_crop_stats = list(
        Planting.objects.values('crop__name').annotate(
            total_ha=Sum('area_ha'),
            total_rev=Sum('revenue_mwk'),
            plantings_count=Count('id')
        ).order_by('-total_ha')[:8]
    )
    max_crop_ha = max((float(c['total_ha'] or 0) for c in raw_crop_stats), default=0.0)
    crop_stats = []
    for c in raw_crop_stats:
        ha = float(c['total_ha'] or 0)
        pct = min(100, round((ha / max_crop_ha) * 100)) if max_crop_ha > 0 else 0
        crop_stats.append({**c, 'pct_of_top': max(pct, 6) if ha > 0 else 0})

    # Live District Climate Vulnerability Radar (derived from real DB records)
    from climate.models import WeatherStation
    climate_radar = []
    for dist in db_districts[:5]:
        latest_rec = (
            ClimateRecord.objects.filter(district=dist, record_type='historical')
            .order_by('-year', '-month')
            .first()
        )
        dist_ndvi = (
            SatelliteParcel.objects.filter(farm__district=dist).aggregate(Avg('mean_ndvi'))['mean_ndvi__avg']
        )
        has_trigger = policies.filter(farm__district=dist, status='triggered').exists()
        st = WeatherStation.objects.filter(district=dist, is_active=True).first()
        dry_days = (latest_rec.dry_spell_days_max or 0) if latest_rec else None
        rain_mm = float(latest_rec.rainfall_mm) if (latest_rec and latest_rec.rainfall_mm is not None) else None

        if has_trigger or (dry_days is not None and dry_days >= 14):
            badge_label = 'Trigger Active'
            badge_class = 'bg-amber-400/15 text-amber-400'
            border_class = 'border-amber-400/30'
        elif dry_days is not None and dry_days >= 8:
            badge_label = 'Watch Phase'
            badge_class = 'bg-sky-400/15 text-sky-400'
            border_class = 'border-white/10'
        elif latest_rec or dist_ndvi is not None:
            ndvi_str = f" (NDVI {float(dist_ndvi):.2f})" if dist_ndvi is not None else ""
            badge_label = f'Optimal{ndvi_str}'
            badge_class = 'bg-leaf/15 text-leaf'
            border_class = 'border-white/5'
        else:
            badge_label = 'No Data Yet'
            badge_class = 'bg-white/10 text-muted'
            border_class = 'border-white/5'

        parts = []
        if dry_days is not None:
            parts.append(f"Max dry spell: {dry_days} days")
        if rain_mm is not None:
            parts.append(f"Latest monthly rain: {rain_mm:.0f} mm ({latest_rec.year}-{latest_rec.month:02d})")
        if dist_ndvi is not None and 'Optimal' not in badge_label:
            parts.append(f"Avg NDVI: {float(dist_ndvi):.2f}")
        if st:
            parts.append(f"Station: {st.station_id}")
        summary = " · ".join(parts) if parts else "Connect a weather station or sync 10-year climate history to monitor this district."

        climate_radar.append({
            'district': dist.name,
            'region': dist.get_region_display(),
            'badge_label': badge_label,
            'badge_class': badge_class,
            'border_class': border_class,
            'summary': summary,
        })

    return render(request, 'core/admin_portal.html', {
        'active_nav': 'admin_portal',
        'total_farmers': total_farmers,
        'total_farms': total_farms,
        'active_districts_count': active_districts_count,
        'female_count': female_count,
        'female_pct': female_pct,
        'gender_recorded_count': gender_recorded_count,
        'youth_count': youth_count,
        'youth_pct': youth_pct,
        'age_recorded_count': age_recorded_count,
        'total_land_ha': total_land_ha,
        'total_plantings': total_plantings,
        'total_cost': total_cost,
        'total_revenue': total_revenue,
        'total_net_margin': total_net_margin,
        'total_parcels': total_parcels,
        'avg_ndvi': round(avg_ndvi, 2),
        'total_policies': total_policies,
        'total_sum_insured': total_sum_insured,
        'total_payouts': total_payouts,
        'triggered_policies_count': triggered_policies_count,
        'farmers_data': farmers_data,
        'crop_stats': crop_stats,
        'climate_radar': climate_radar,
        'districts_list': districts_list,
    })

