"""Market-specific roles; explicit database choices override legacy settings."""
from django.conf import settings

from .models import MarketPermission
from .services import EconomyError
from .task_services import require_pilot

Role = MarketPermission.Role


def legacy_role_ids(setting):
    try:
        return {int(value.strip()) for value in getattr(settings, setting, "").split(",")
                if value.strip()}
    except (AttributeError, TypeError, ValueError):
        return set()


def configured_role(player_id):
    """Raw configured role, even for an ineligible player (for admin/audit)."""
    role = MarketPermission.objects.filter(player_id=player_id).values_list("role", flat=True).first()
    if role is not None:
        # Explicit NONE must override legacy Manager as well as Operator.
        return role if role in Role.values else Role.NONE
    if player_id in legacy_role_ids("COMMUNITY_MARKET_MANAGER_IDS"):
        return Role.MANAGER
    if player_id in legacy_role_ids("COMMUNITY_MARKET_OPERATOR_IDS"):
        return Role.OPERATOR
    return Role.NONE


def effective_role(player_id):
    try:
        require_pilot(player_id)
    except EconomyError:
        return Role.NONE
    return configured_role(player_id)
