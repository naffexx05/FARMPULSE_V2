from .models import Farm


def get_active_farm(request, prefetch_crops=False):
    """
    Resolve the currently active Farm workspace for the logged-in user
    using `request.session['active_farm_id']`. Falls back to the user's
    first farm and persists it in the session.
    """
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return None

    qs = Farm.objects.filter(owner=user).select_related('district')
    if prefetch_crops:
        qs = qs.prefetch_related('preferred_crops')

    active_id = request.session.get('active_farm_id')
    farm = None
    if active_id:
        farm = qs.filter(pk=active_id).first()

    if farm is None:
        farm = qs.first()
        if farm is not None and hasattr(request, 'session'):
            request.session['active_farm_id'] = farm.pk

    return farm
