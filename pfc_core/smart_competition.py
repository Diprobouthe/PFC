"""Optional competition context; never changes routing or recommendations."""
import logging
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.utils import timezone
from matches.models import MatchPlayer
from tournaments.models import Tournament, VSLineup

logger = logging.getLogger(__name__)

def active_competitions(player):
    now = timezone.now()
    player_id = getattr(player, "pk", player)
    if not isinstance(player_id, int):
        return []
    try:
        with transaction.atomic():
            matches = MatchPlayer.objects.filter(player_id=player_id).values("match__tournament_id")
            lineups = VSLineup.objects.filter(players__pk=player_id).values("match__tournament_id")
            membership = (Q(melee_players__player_id=player_id)
                          | Q(pk__in=matches) | Q(pk__in=lineups)
                          | Q(is_melee=False, tournamentteam__is_active=True,
                              tournamentteam__team__players__pk=player_id))
            return list(Tournament.objects.filter(
                membership, is_active=True, is_archived=False,
                start_date__lte=now, end_date__gte=now,
            ).exclude(automation_status="completed").order_by("start_date", "pk").distinct().values("id", "name"))
    except Exception:
        logger.exception("Optional SMART competition context unavailable")
        return []
