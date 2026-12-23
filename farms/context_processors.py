from .models import Farm
from .services import get_active_farm


def active_farm_context(request):
    """
    Expose `active_farm` and `user_farms` to all templates so the sidebar
    farm switcher works seamlessly across every module.
    """
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {'active_farm': None, 'user_farms': []}

    user_farms = list(Farm.objects.filter(owner=user).select_related('district').order_by('name'))
    active_farm = get_active_farm(request)
    return {
        'active_farm': active_farm,
        'user_farms': user_farms,
    }
