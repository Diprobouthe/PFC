"""Pre-start roster evidence. Never infer absence or debit from silence.

Tournament row is the common lock for registration, check-in, and generation.
GPS is a voluntary point-in-time browser observation; coordinates are discarded.
"""
from datetime import timedelta
from django.db import transaction
from django.utils import timezone
from .models import TournamentCheckIn, TournamentCheckInRecord
from .services import EconomyError

S = TournamentCheckInRecord.Status
PRESENT = (S.GPS, S.MANUAL)


def _locked(tournament_id):
    from tournaments.models import Tournament
    t = Tournament.objects.select_for_update().get(pk=tournament_id)
    if not t.is_melee or not t.is_active or t.is_archived or t.melee_teams_generated or t.matches.exists():
        raise EconomyError("Check-in is available only before individual-roster generation")
    return t


def _record(checkin, registration):
    row, _ = TournamentCheckInRecord.objects.get_or_create(
        checkin=checkin, registration_id_snapshot=registration.pk,
        player_id=registration.player_id)
    return row


def roster(checkin):
    regs = list(checkin.tournament.melee_players.select_related("player").order_by("player__name", "pk"))
    records = {(r.registration_id_snapshot, r.player_id): r for r in checkin.records.all()}
    result = []
    for reg in regs:
        record = records.get((reg.pk, reg.player_id))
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
    registrations = list(t.melee_players.all())
    sync_existing_presence(t, checkin, registrations)
    pending = []
    for reg in registrations:
        row = _record(checkin, reg)
        if row.status in (S.PENDING, S.SELF):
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
    if len(venues) != 1 or not venues[0].allows_physical_operation():
        return None
    return venues[0]


def checkin_url(tournament):
    from django.urls import reverse
    venue = physical_venue(tournament)
    if venue:
        return f"{reverse('billboard:list')}?action=arrival&court_id={venue.pk}"
    return reverse('tournament_checkin_player', args=[tournament.pk])


def _confirm_from_presence(row, entry):
    """The persisted, GPS-protected Billboard entry is the authority."""
    if row.gps_confirmed_at is not None:
        return
    row.self_confirmed_at = entry.created_at
    row.gps_confirmed_at = entry.created_at
    row.status = S.GPS
    row.save(update_fields=["status", "self_confirmed_at", "gps_confirmed_at"])
    from .entry_services import release_arrival_guarantee
    release_arrival_guarantee(row.checkin.tournament_id, row.registration_id_snapshot, row.player_id)


def _verified_presence(venue, codenames, now):
    from billboard.models import BillboardEntry
    from billboard.presence_query import current_presence
    # Match-generated occupancy and legacy manual rows without GPS provenance
    # cannot irrevocably lock a tournament registration.
    entries = current_presence(BillboardEntry.objects.filter(
        court_complex=venue, codename__in=codenames,
        presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
        location_verification__in=[key for key, _ in BillboardEntry.LOCATION_VERIFICATION_CHOICES],
        created_at__gte=now-timedelta(hours=2), created_at__lte=now,
    ), now=now)
    found = {}
    for entry in entries:
        found.setdefault(entry.codename, entry)
    return found


def sync_existing_presence(tournament, checkin, registrations):
    from friendly_games.models import PlayerCodename
    venue = physical_venue(tournament)
    if not venue:
        return
    names = dict(PlayerCodename.objects.filter(
        player_id__in=[r.player_id for r in registrations]).values_list("player_id", "codename"))
    entries = _verified_presence(venue, names.values(), timezone.now())
    for reg in registrations:
        entry = entries.get(names.get(reg.player_id))
        if entry:
            _confirm_from_presence(_record(checkin, reg), entry)


@transaction.atomic
def confirm_from_billboard(entry_id):
    """Link the existing accepted GPS entry to open same-venue tournaments."""
    from billboard.models import BillboardEntry
    from friendly_games.models import PlayerCodename
    from tournaments.models import Tournament
    entry = BillboardEntry.objects.filter(pk=entry_id, action_type="AT_COURTS", is_active=True,
        presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
        location_verification__in=[key for key, _ in BillboardEntry.LOCATION_VERIFICATION_CHOICES]).first()
    if not entry:
        return
    player_id = PlayerCodename.objects.filter(codename=entry.codename).values_list("player_id", flat=True).first()
    if not player_id:
        return
    ids = list(Tournament.objects.filter(
        attendance_checkin__closed_at__isnull=True, attendance_checkin__isnull=False,
        is_melee=True, is_active=True, is_archived=False, melee_teams_generated=False,
        melee_players__player_id=player_id).order_by("pk").values_list("pk", flat=True))
    # Acquire all tournament locks before any guarantee ledger/issuer lock.
    for t in Tournament.objects.select_for_update().filter(pk__in=ids).order_by("pk"):
        checkin = TournamentCheckIn.objects.filter(tournament=t, closed_at__isnull=True).first()
        reg = t.melee_players.filter(player_id=player_id).first()
        if not checkin or not reg or not t.is_active or t.is_archived or t.melee_teams_generated or t.matches.exists():
            continue
        venue = physical_venue(t)
        if venue and venue.pk == entry.court_complex_id:
            sync_existing_presence(t, checkin, [reg])


@transaction.atomic
def mark_registration(*, tournament_id, registration_id, status, operator_player_id=None, operator_user_id=None):
    t = _locked(tournament_id)
    checkin = TournamentCheckIn.objects.filter(tournament=t, closed_at__isnull=True).first()
    reg = t.melee_players.filter(pk=registration_id).first()
    if not checkin or not reg:
        raise EconomyError("Registration is no longer available")
    if status not in (S.MANUAL, S.ABSENT, S.PENDING):
        raise EconomyError("Invalid organizer decision")
    sync_existing_presence(t, checkin, [reg])
    row = _record(checkin, reg)
    if row.gps_confirmed_at is not None or row.status == S.GPS:
        raise EconomyError("GPS-confirmed attendance is locked; the organizer cannot remove or reset it")
    row.status = status
    row.operator_at = timezone.now()
    row.operator_player_id = operator_player_id
    row.operator_user_id = operator_user_id
    row.save(update_fields=["status", "operator_at", "operator_player", "operator_user"])
    return row


def minimum_confirmed(tournament):
    return max(4, 2 * {'tete_a_tete': 1, 'doublets': 2, 'triplets': 3}.get(tournament.melee_format, 2))


def prepare_checked_roster(tournament):
    """Called under the existing atomic Tournament generation lock.

    No open check-in = exact legacy path. Never remove an unanswered entry.
    Explicitly reported absences are removed before the draw, with the
    existing pre-start fee refund hook for fees. Guarantees are released
    for attendance and only explicit absences remain reserved for settlement.
    """
    checkin = TournamentCheckIn.objects.filter(tournament=tournament).first()
    if not checkin:
        return None
    if checkin.closed_at:
        raise EconomyError("Check-in was already finalized")
    sync_existing_presence(tournament, checkin, list(tournament.melee_players.all()))
    rows = roster(checkin)
    if any(row["status"] in (S.PENDING, S.SELF) for row in rows):
        raise EconomyError("Resolve every pending check-in before generating teams")
    present = [row for row in rows if row["status"] in PRESENT]
    required = minimum_confirmed(tournament)
    if len(present) < required:
        raise EconomyError(f"At least {required} confirmed players are required for this format")
    if any(row["record"] and row["record"].gps_confirmed_at
           and row["status"] != S.GPS for row in rows):
        raise EconomyError("GPS-confirmed attendance cannot be overridden")
    from .entry_services import release_arrival_guarantee, reserve_confirmed_absence
    for row in present:
        reg = row["registration"]
        release_arrival_guarantee(tournament.pk, reg.pk, reg.player_id)
    for row in rows:
        if row["status"] == S.ABSENT:
            reserve_confirmed_absence(tournament, row["registration"])
    absent_ids = [row["registration"].pk for row in rows if row["status"] == S.ABSENT]
    if absent_ids:
        tournament.melee_players.filter(pk__in=absent_ids).delete()
    return checkin


def close_checked_roster(checkin):
    if checkin:
        checkin.closed_at = timezone.now()
        checkin.save(update_fields=["closed_at"])


def protected_registration(registration):
    """Call under the tournament lock for any removal or identity replacement."""
    return TournamentCheckInRecord.objects.filter(
        checkin__tournament_id=registration.tournament_id,
        checkin__closed_at__isnull=True,
        registration_id_snapshot=registration.pk,
        player_id=registration.player_id,
        gps_confirmed_at__isnull=False,
    ).exists()


@transaction.atomic
def guard_registration_delete(registration):
    # Skip legacy tournaments without any check-in, preserving their lifecycle.
    if not TournamentCheckIn.objects.filter(tournament_id=registration.tournament_id,
                                            closed_at__isnull=True).exists():
        return
    from tournaments.models import Tournament
    t = Tournament.objects.select_for_update().get(pk=registration.tournament_id)
    if t.is_active and not t.is_archived and not t.melee_teams_generated and protected_registration(registration):
        raise EconomyError("GPS-confirmed player cannot be removed by the organizer")
