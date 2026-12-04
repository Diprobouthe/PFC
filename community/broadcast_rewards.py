"""Server-attested, voluntary Match Tracking broadcast contributions."""
import logging
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from .integration import pilot_config, _eligible, _player_id
from .models import HelperEvent, LedgerTransaction
from .service_pricing import enabled
from .services import _amount, _lock_issuer, _post, player_wallet, active_policy

logger = logging.getLogger(__name__)

def capture_broadcast(request, match_type, match_pk, authorization, shot):
    if not enabled():
        return
    try:
        from pfc_core.session_utils import CodenameSessionManager
        from match_tracking.models import TrackingAuthorization
        config = pilot_config()
        actor = _player_id(CodenameSessionManager.get_logged_in_codename(request))
        if not _eligible(config, actor, timezone.now()):
            return
        if not TrackingAuthorization.objects.filter(pk=authorization.pk, is_active=True,
                broadcast_permitted=True, tracking_session__match_type=match_type,
                tracking_session__match_pk=match_pk).exists():
            return
        HelperEvent.objects.get_or_create(kind="match_broadcast", player_id=actor,
            source_id=f"{match_type}:{match_pk}", evidence_id=str(shot.pk))
    except Exception:
        logger.exception("Could not record broadcast reward evidence")

@transaction.atomic
def reward_broadcast(match_type, match_pk):
    if not enabled():
        return
    from practice.models import Shot
    from friendly_games.models import FriendlyGame
    from matches.models import Match
    from django.db.models import Count
    if match_type == "match":
        if not Match.objects.filter(pk=match_pk, status__iexact="completed").exists():
            return
    elif match_type == "game":
        if not FriendlyGame.objects.filter(pk=match_pk, status="COMPLETED",
                validation_status="FULLY_VALIDATED").exists():
            return
    else:
        return
    config = pilot_config()
    if not config:
        return
    source = f"{match_type}:{match_pk}"
    # A recorded shot must still exist (undo does not earn anything). Only
    # authorized, publicly broadcast attempts are captured by the server.
    events = HelperEvent.objects.filter(kind="match_broadcast", source_id=source,
                                        created_at__gte=config[1])
    from django.db.models import Exists, OuterRef, CharField
    from django.db.models.functions import Cast
    # The source_id and evidence_id are immutable server-created references.
    valid = Shot.objects.filter(session__match_tracking_link__tracking_session__match_type=match_type,
                                session__match_tracking_link__tracking_session__match_pk=match_pk).annotate(
        evidence=Cast("pk", output_field=CharField())).filter(evidence=OuterRef("evidence_id"))
    actors = list(events.annotate(valid=Exists(valid)).filter(valid=True).values("player_id")
                  .annotate(n=Count("evidence_id", distinct=True))
                  .filter(n__gte=max(1, settings.COMMUNITY_BROADCAST_MIN_SHOTS))
                  .order_by("player_id").values_list("player_id", flat=True))
    if not actors:
        return
    issuer = _lock_issuer()
    units = _amount(settings.COMMUNITY_BROADCAST_UNITS)
    policy = active_policy()
    for actor in actors:
        if not _eligible(config, actor, timezone.now()):
            continue
        key = f"reward:broadcast:{actor}:{source}"
        if LedgerTransaction.objects.filter(event_key=key).exists():
            continue
        _post(event_key=key, kind=LedgerTransaction.Kind.MINT, reason="match_broadcast",
              source_type="match_broadcast", source_id=source, policy=policy,
              changes=[(issuer, -units), (player_wallet(actor), units)])

def schedule_broadcast_reward(match_type, match_pk):
    if not enabled():
        return
    def callback():
        try:
            reward_broadcast(match_type, match_pk)
        except Exception:
            logger.exception("Broadcast reward failed: %s:%s", match_type, match_pk)
    transaction.on_commit(callback)
