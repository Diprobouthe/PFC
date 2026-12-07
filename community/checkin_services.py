"""Pre-start roster evidence. Never infer absence or debit from silence.

Tournament row is the common lock for registration, check-in, and generation.
GPS is a voluntary point-in-time browser observation; coordinates are discarded.
"""
from datetime import timedelta
from math import isfinite
from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from .models import TournamentCheckIn, TournamentCheckInRecord
from .services import EconomyError

S = TournamentCheckInRecord.Status
PRESENT = (S.SELF, S.GPS, S.MANUAL)


def _locked(tournament_id):
    from tournaments.models import Tournament
    t = Tournament.objects.select_for_update().get(pk=tournament_id)
    if not t.is_melee or not t.is_active or t.is_archived or t.melee_teams_generated or t.matches.exists():
        raise EconomyError("Check-in is available only before individual-roster generation")
    return t


def _record(checkin, registration):
    row, _ = TournamentCheckInRecord.objects.get_or_create(
        checkin=checkin, registration_id_snapshot=registration.pk,
        defaults={"player_id": registration.player_id})
    if row.player_id != registration.player_id:
        # A legacy pre-start player swap must not inherit another's attendance.
        row.player_id = registration.player_id
        row.status = S.PENDING
        row.self_confirmed_at = row.gps_confirmed_at = row.operator_at = None
        row.operator_player_id = row.operator_user_id = None
        row.save()
    return row


def roster(checkin):
    regs = list(checkin.tournament.melee_players.select_related("player").order_by("player__name", "pk"))
    records = {r.registration_id_snapshot: r for r in checkin.records.all()}
    result = []
    for reg in regs:
        record = records.get(reg.pk)
        if record and record.player_id != reg.player_id:
            record = None
        result.append({"registration": reg, "status": record.status if record else S.PENDING,
                       "record": record})
    return result


@transaction.atomic
def request_checkin(tournament_id):
    t = _locked(tournament_id)
    checkin, _ = TournamentCheckIn.objects.get_or_create(tournament=t)
    if checkin.closed_at:
        raise EconomyError("Check-in has closed")
    now = timezone.now()
    if checkin.last_requested_at and now - checkin.last_requested_at < timedelta(seconds=60):
        return checkin
    pending = []
    for reg in t.melee_players.all():
        row = _record(checkin, reg)
        if row.status == S.PENDING:
            pending.append(reg.player_id)
    checkin.last_requested_at = now
    checkin.save(update_fields=["last_requested_at"])
    from pfc_events.push_notifications import notify_tournament_checkin
    notify_tournament_checkin(t, pending)
    return checkin


def physical_venue(tournament):
    from courts.models import CourtComplex
    from tournaments.models import TournamentCourt
    court_ids = TournamentCourt.objects.filter(tournament=tournament).values_list("court_id", flat=True)
    venues = list(CourtComplex.objects.filter(courts__id__in=court_ids).distinct()[:2])
    if len(venues) != 1 or not venues[0].has_coordinates():
        return None
    return venues[0]


def gps_in_range(tournament, location):
    from courts.proximity import distance_metres
    venue = physical_venue(tournament)
    if not venue:
        return False
    try:
        lat = float(location.get("latitude"))
        lon = float(location.get("longitude"))
        accuracy = float(location.get("accuracy"))
        radius = float(settings.PFC_FRIENDLY_COURT_PROXIMITY_METERS)
        if not (all(isfinite(x) for x in (lat, lon, accuracy, radius))
                and -90 <= lat <= 90 and -180 <= lon <= 180
                and 0 <= accuracy <= min(100, radius)):
            return False
        return distance_metres(lat, lon, float(venue.latitude), float(venue.longitude)) <= radius
    except (TypeError, ValueError, AttributeError):
        return False


@transaction.atomic
def self_checkin(*, tournament_id, player_id, method, location=None):
    t = _locked(tournament_id)
    checkin = TournamentCheckIn.objects.filter(tournament=t, closed_at__isnull=True).first()
    reg = t.melee_players.filter(player_id=player_id).first()
    if not checkin or not reg:
        raise EconomyError("No open check-in for your registration")
    row = _record(checkin, reg)
    if row.status == S.MANUAL:
        return row
    if row.status == S.ABSENT:
        raise EconomyError("The organizer has marked you absent. Ask the organizer to correct it.")
    if method not in ("self", "gps"):
        raise EconomyError("Invalid check-in method")
    if method == "gps" and not gps_in_range(t, location):
        raise EconomyError("GPS could not verify this venue. Use self check-in or ask the organizer.")
    now = timezone.now()
    row.self_confirmed_at = row.self_confirmed_at or now
    if method == "gps":
        row.gps_confirmed_at = row.gps_confirmed_at or now
        row.status = S.GPS
    elif row.status != S.GPS:
        row.status = S.SELF
    row.save(update_fields=["status", "self_confirmed_at", "gps_confirmed_at"])
    return row


@transaction.atomic
def mark_registration(*, tournament_id, registration_id, status, operator_player_id=None, operator_user_id=None):
    t = _locked(tournament_id)
    checkin = TournamentCheckIn.objects.filter(tournament=t, closed_at__isnull=True).first()
    reg = t.melee_players.filter(pk=registration_id).first()
    if not checkin or not reg:
        raise EconomyError("Registration is no longer available")
    if status not in (S.MANUAL, S.ABSENT, S.PENDING):
        raise EconomyError("Invalid organizer decision")
    row = _record(checkin, reg)
    row.status = status
    row.operator_at = timezone.now()
    row.operator_player_id = operator_player_id
    row.operator_user_id = operator_user_id
    row.save(update_fields=["status", "operator_at", "operator_player", "operator_user"])
    return row


def prepare_checked_roster(tournament):
    """Called under the existing atomic Tournament generation lock.

    No open check-in = exact legacy path. Never remove an unanswered entry.
    Explicitly reported absences are removed before the draw, with the
    existing pre-start fee refund hook. No automatic financial sanction.
    """
    checkin = TournamentCheckIn.objects.filter(tournament=tournament).first()
    if not checkin:
        return None
    if checkin.closed_at:
        raise EconomyError("Check-in was already finalized")
    rows = roster(checkin)
    if any(row["status"] == S.PENDING for row in rows):
        raise EconomyError("Resolve every pending check-in before generating teams")
    present = [row for row in rows if row["status"] in PRESENT]
    if len(present) < 4:
        raise EconomyError("At least four confirmed players are required")
    absent_ids = [row["registration"].pk for row in rows if row["status"] == S.ABSENT]
    if absent_ids:
        tournament.melee_players.filter(pk__in=absent_ids).delete()
    return checkin


def close_checked_roster(checkin):
    if checkin:
        checkin.closed_at = timezone.now()
        checkin.save(update_fields=["closed_at"])
