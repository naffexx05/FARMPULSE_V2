from django.db.models import Q


def notifications_context(request):
    """
    Expose recent persisted AdvisoryAlert records for the topbar notification bell.
    Returns empty lists safely for anonymous users or before migrations.
    """
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {'nav_alerts': [], 'nav_alerts_count': 0}

    try:
        from .models import AdvisoryAlert

        profile = getattr(user, 'profile', None)
        is_admin = bool(
            user.is_staff
            or user.is_superuser
            or (profile and profile.role in ('admin', 'extension_officer'))
        )
        if is_admin:
            alerts = list(AdvisoryAlert.objects.select_related('recipient', 'created_by')[:6])
        else:
            district_names = {'All Districts'}
            if profile and profile.preferred_district:
                district_names.add(profile.preferred_district)
            if profile and profile.district_id and profile.district:
                district_names.add(profile.district.name)
            q = Q(recipient=user) | (Q(recipient__isnull=True) & Q(target_district__in=district_names))
            alerts = list(AdvisoryAlert.objects.filter(q).select_related('created_by')[:6])

        return {'nav_alerts': alerts, 'nav_alerts_count': len(alerts)}
    except Exception:
        return {'nav_alerts': [], 'nav_alerts_count': 0}
