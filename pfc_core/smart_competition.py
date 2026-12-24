"""Conservative competition context; never changes a player's registration."""
from django.db.models import Q
from django.utils import timezone
from tournaments.models import Tournament

def active_competitions(player):
    now = timezone.now()
    membership = Q(melee_players__player=player)
    if player.team_id:
        membership |= Q(is_melee=False, teams__pk=player.team_id)
    return list(Tournament.objects.filter(
        membership, is_active=True, is_archived=False,
        start_date__lte=now, end_date__gte=now,
    ).exclude(automation_status="completed").order_by("start_date", "pk").distinct().values("id", "name"))
