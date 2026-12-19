"""One display predicate for the Home preview and the public scoreboard list."""
from django.db.models import Q

from .models import LiveScoreboard


def active_scoreboards():
    """Match LiveScoreboard.is_match_active(), including tournament precedence."""
    return LiveScoreboard.objects.filter(is_active=True).filter(
        Q(tournament_match__status__in=("active", "pending_verification"))
        | Q(tournament_match__isnull=True, friendly_game__status__in=("ACTIVE", "READY"))
    ).order_by("-updated_at", "-pk")
