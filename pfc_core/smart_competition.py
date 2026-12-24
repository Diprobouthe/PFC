"""Conservative competition context; never changes a player's registration."""
from django.db.models import Q
from django.utils import timezone
from tournaments.models import Tournament

def active_competitions(player):
    now = timezone.now()
    player_id = getattr(player, "pk", player)
    if not isinstance(player_id, int):
        return []
    membership = Q(melee_players__player_id=player_id)
    team_id = getattr(player, "team_id", None)
    if team_id:
        membership |= Q(is_melee=False, teams__pk=team_id)
    return list(Tournament.objects.filter(
        membership, is_active=True, is_archived=False,
        start_date__lte=now, end_date__gte=now,
    ).exclude(automation_status="completed").order_by("start_date", "pk").distinct().values("id", "name"))
