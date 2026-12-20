"""Reward useful crowd reports while retaining the original estimate for audit."""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .integration import pilot_config, _eligible, _player_id, _grant
from .models import CrowdReportEvent
from .services import _lock_issuer

logger = logging.getLogger(__name__)
# Multiple updates in a day are encouraged; rapid repeat submissions are not.
COOLDOWN_MINUTES = 15
MAX_REWARDED_PER_DAY = 4


@transaction.atomic
def process_crowd_report(event_id):
    config = pilot_config()
    if not config:
        return
    _lock_issuer()
    event = CrowdReportEvent.objects.filter(pk=event_id).first()
    if not event or event.rewarded or not _eligible(config, event.player_id, event.created_at):
        return
    from courts.models import CourtComplex
    if not CourtComplex.objects.filter(pk=event.court_id_snapshot, operational_enabled=True, community_rewards_enabled=True).exists():
        return
    if CrowdReportEvent.objects.filter(
        player_id=event.player_id, rewarded=True,
        created_at__gte=event.created_at - timedelta(minutes=COOLDOWN_MINUTES),
        created_at__lte=event.created_at + timedelta(minutes=COOLDOWN_MINUTES),
    ).exists():
        return
    from datetime import datetime, time
    day = event.created_at.astimezone(config[2]).date()
    start = datetime.combine(day, time.min, tzinfo=config[2])
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=config[2])
    if CrowdReportEvent.objects.filter(
        player_id=event.player_id, rewarded=True,
        created_at__gte=start, created_at__lt=end,
    ).count() >= MAX_REWARDED_PER_DAY:
        return
    _grant(config, event.player_id, "crowd_report", "crowd_report_event",
           event.pk, event.created_at)
    event.rewarded = True
    event.save(update_fields=["rewarded"])


def record_report(report, codename, count):
    """Capture each successful submitted report, not a confirmation."""
    config = pilot_config()
    if not config or not report.court_complex.allows_venue_rewards():
        return
    try:
        with transaction.atomic():
            player_id = _player_id(codename)
            if not _eligible(config, player_id, timezone.now()):
                return
            event = CrowdReportEvent.objects.create(
                player_id=player_id, court_id_snapshot=report.court_complex_id,
                report_id_snapshot=report.pk, reported_count=count,
            )
            def callback():
                try:
                    process_crowd_report(event.pk)
                except Exception:
                    logger.exception("Crowd reward failed: event=%s", event.pk)
            transaction.on_commit(callback)
    except Exception:
        logger.exception("Crowd report snapshot failed: report=%s", report.pk)
