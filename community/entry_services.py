"""CB entry fee and participation guarantee escrow, separate from prizes and results.

Every writer locks Tournament -> EntryPlan -> issuer. Only authenticated
self-registration with the displayed amount can debit a player Wallet.
No voucher, third-party registration or implicit mint is used.
"""
from django.db import transaction
from django.utils import timezone
from .models import LedgerTransaction, TournamentEntryPlan, TournamentEntryPayment, Wallet
from .services import (EconomyError, _amount, _lock_issuer, _post,
                       escrow_wallet, player_wallet, treasury_wallet)
from .task_services import require_pilot
from .market_services import is_manager

S = TournamentEntryPlan.Status
P = TournamentEntryPayment.Status
K = LedgerTransaction.Kind


def entry_escrow(plan):
    return escrow_wallet(f"entry:{plan.pk}")


@transaction.atomic
def create_entry_plan(*, tournament, actor_id, fee_units, treasury_funded=False, guarantee=False):
    from tournaments.models import Tournament
    require_pilot(actor_id)
    _amount(fee_units)
    t = Tournament.objects.select_for_update().get(pk=tournament.pk)
    if (not t.is_melee or not t.is_active or t.is_archived or t.melee_teams_generated
            or t.matches.exists() or t.melee_players.exists()
            or t.registration_type != "free"):
        raise EconomyError("CB entry fees require a new individual-registration tournament")
    from .models import TournamentPrizePlan
    prize = TournamentPrizePlan.objects.filter(tournament=t).first()
    if not guarantee and treasury_funded != bool(prize and prize.community_funded):
        raise EconomyError("Entry revenue must follow the approved prize funding source")
    if treasury_funded and not is_manager(actor_id):
        raise EconomyError("Community treasury authorization required")
    _lock_issuer()
    beneficiary = treasury_wallet() if treasury_funded or guarantee else player_wallet(actor_id)
    return TournamentEntryPlan.objects.create(
        tournament=t, organizer_id=actor_id, beneficiary=beneficiary, fee_units=fee_units,
        mode=TournamentEntryPlan.Mode.GUARANTEE if guarantee else TournamentEntryPlan.Mode.FEE)


def entry_plan(tournament):
    return TournamentEntryPlan.objects.filter(tournament=tournament).first()


def _post_payment(payment, action, kind, reason, changes):
    return _post(event_key=f"entry:{payment.pk}:{action}", kind=kind, reason=reason,
                 source_type="tournament_entry", source_id=payment.pk, changes=changes)


@transaction.atomic
def collect_entry(*, tournament, registration, actor_id, confirmed_units):
    """Called only inside the authoritative registration transaction."""
    from tournaments.models import Tournament
    t = Tournament.objects.select_for_update().get(pk=tournament.pk)
    plan = TournamentEntryPlan.objects.select_for_update().filter(tournament=t).first()
    if not plan:
        return None
    if (plan.status != S.OPEN or not t.is_active or t.is_archived or
            t.melee_teams_generated or t.matches.exists() or timezone.now() >= t.start_date):
        raise EconomyError("Paid registration is closed")
    if (registration.tournament_id != t.pk or registration.player_id != actor_id or
            type(confirmed_units) is not int or confirmed_units != plan.fee_units):
        raise EconomyError("Confirm the displayed CB amount using your own signed-in Wallet")
    require_pilot(actor_id)
    _lock_issuer()
    payment = TournamentEntryPayment.objects.create(plan=plan, registration=registration,
                                                      player_id=actor_id, units=plan.fee_units)
    _post_payment(payment, "reserve", K.RESERVE,
                  "tournament_guarantee_reserve" if plan.is_guarantee else "tournament_entry_fee",
                  [(player_wallet(actor_id), -payment.units), (entry_escrow(plan), payment.units)])
    return payment


def verify_paid_roster(tournament):
    """At the existing locked roster boundary; no sporting rules are changed."""
    plan = entry_plan(tournament)
    if not plan:
        return
    if plan.status != S.OPEN or not tournament.is_active or tournament.is_archived:
        raise EconomyError("Paid tournament is closed")
    registered = set(tournament.melee_players.values_list("pk", "player_id"))
    statuses = (P.HELD, P.REFUNDED) if plan.is_guarantee else (P.HELD,)
    payments = plan.payments.filter(status__in=statuses, units=plan.fee_units)
    if plan.is_guarantee:
        payments = payments.filter(registration__isnull=False)
    paid = set(payments.values_list("registration_id", "player_id"))
    if plan.is_guarantee:
        from .models import TournamentCheckIn
        if not TournamentCheckIn.objects.filter(tournament=tournament, closed_at__isnull=True).exists():
            raise EconomyError("Open and resolve tournament check-in before starting a Participation Guarantee event")
    if registered != paid:
        raise EconomyError("Every registered player must have a valid confirmed entry payment")


def _refund(payment, plan):
    _post_payment(payment, "refund", K.REFUND,
                  "tournament_guarantee_release" if plan.is_guarantee else "tournament_entry_refund",
                  [(entry_escrow(plan), -payment.units), (player_wallet(payment.player_id), payment.units)])
    payment.status = P.REFUNDED
    payment.closed_at = timezone.now()
    payment.save(update_fields=["status", "closed_at"])


@transaction.atomic
def release_arrival_guarantee(tournament_id, registration_id, player_id):
    """Release only from the authoritative GPS or frozen manual check-in path."""
    from tournaments.models import Tournament
    Tournament.objects.select_for_update().get(pk=tournament_id)
    plan = TournamentEntryPlan.objects.select_for_update().filter(
        tournament_id=tournament_id, mode=TournamentEntryPlan.Mode.GUARANTEE, status=S.OPEN).first()
    if not plan:
        return
    payment = plan.payments.select_for_update().filter(
        registration_id=registration_id, player_id=player_id, status=P.HELD).first()
    if payment:
        _lock_issuer()
        _refund(payment, plan)


def reserve_confirmed_absence(tournament, registration):
    """Called only during atomic roster freeze; keep escrow refundable on event cancellation."""
    plan = TournamentEntryPlan.objects.select_for_update().filter(
        tournament=tournament, mode=TournamentEntryPlan.Mode.GUARANTEE, status=S.OPEN).first()
    if not plan:
        return
    if timezone.now() < tournament.start_date:
        raise EconomyError("Wait until the scheduled start before confirming a guarantee absence")
    from .models import TournamentCheckInRecord
    if not TournamentCheckInRecord.objects.filter(checkin__tournament=tournament,
            checkin__closed_at__isnull=True, registration_id_snapshot=registration.pk,
            player_id=registration.player_id, status=TournamentCheckInRecord.Status.ABSENT,
            gps_confirmed_at__isnull=True).exists():
        raise EconomyError("Absence must be explicitly confirmed at check-in")
    payment = plan.payments.select_for_update().filter(registration=registration, status=P.HELD).first()
    if not payment:
        raise EconomyError("Missing held guarantee for confirmed absence")
    payment.status = P.ABSENT
    payment.save(update_fields=["status"])


@transaction.atomic
def withdraw_guarantee(tournament_id, player_id):
    """Self withdrawal before the scheduled start; no inferred penalty."""
    from tournaments.models import Tournament
    t = Tournament.objects.select_for_update().get(pk=tournament_id)
    plan = TournamentEntryPlan.objects.select_for_update().filter(tournament=t, status=S.OPEN,
        mode=TournamentEntryPlan.Mode.GUARANTEE).first()
    if not plan or not t.is_active or t.is_archived or t.melee_teams_generated or t.matches.exists() or timezone.now() >= t.start_date:
        raise EconomyError("Early withdrawal is closed")
    reg = t.melee_players.filter(player_id=player_id).first()
    if reg:
        reg.delete()


@transaction.atomic
def refund_removed_registration(registration):
    """Pre-delete hook: pre-start removal refunds; post-start deletion is blocked."""
    from tournaments.models import Tournament
    if not TournamentEntryPayment.objects.filter(registration=registration, status=P.HELD).exists():
        return
    t = Tournament.objects.select_for_update().get(pk=registration.tournament_id)
    plan = TournamentEntryPlan.objects.select_for_update().get(tournament=t)
    payment = plan.payments.select_for_update().filter(registration=registration, status=P.HELD).first()
    if payment is None:
        return
    if t.melee_teams_generated or t.matches.exists() or plan.status != S.OPEN:
        raise EconomyError("Cannot remove a paid registration after the tournament starts")
    if plan.is_guarantee and timezone.now() >= t.start_date:
        from .models import TournamentCheckInRecord
        if TournamentCheckInRecord.objects.filter(checkin__tournament=t, checkin__closed_at__isnull=True,
                registration_id_snapshot=registration.pk, player_id=registration.player_id,
                status=TournamentCheckInRecord.Status.ABSENT).exists():
            raise EconomyError("Resolve the reported absence in check-in before removing this registration")
    _lock_issuer()
    _refund(payment, plan)


@transaction.atomic
def settle_entries(tournament_id):
    from tournaments.models import Tournament
    from tournaments.player_history import _is_finalized_for_history, _completed_participation_by_player
    if not TournamentEntryPlan.objects.filter(tournament_id=tournament_id).exists():
        return None
    t = Tournament.objects.select_for_update().get(pk=tournament_id)
    plan = TournamentEntryPlan.objects.select_for_update().get(tournament=t)
    if plan.status != S.OPEN:
        return plan
    if t.automation_status != "completed" or not _is_finalized_for_history(t):
        return None
    if plan.is_guarantee:
        if plan.payments.filter(status=P.HELD).exists():
            raise EconomyError("Unresolved participation guarantees; review check-in")
        _lock_issuer()
        for payment in plan.payments.select_for_update().filter(status=P.ABSENT).order_by("pk"):
            _post_payment(payment, "forfeit", K.SETTLE, "tournament_guarantee_forfeit",
                          [(entry_escrow(plan), -payment.units), (treasury_wallet(), payment.units)])
            payment.status = P.FORFEITED
            payment.closed_at = timezone.now()
            payment.save(update_fields=["status", "closed_at"])
        plan.status = S.SETTLED
        plan.closed_at = timezone.now()
        plan.save(update_fields=["status", "closed_at"])
        return plan
    payments = list(plan.payments.select_for_update().filter(status=P.HELD).order_by("pk"))
    if set(t.melee_players.values_list("pk", "player_id")) != {
            (p.registration_id, p.player_id) for p in payments}:
        raise EconomyError("Paid roster mismatch; review before settling")
    _lock_issuer()
    # Players who never actually played (e.g. unmatched waitlist) do not
    # pay for a service they did not receive. Final history is the evidence.
    from tournaments.models import PlayerTournamentHistory
    played = set(PlayerTournamentHistory.objects.filter(tournament=t, matches_played__gt=0)
                 .values_list("player_id", flat=True))
    actual = set(_completed_participation_by_player(t))
    if not played or played != actual:
        return None
    if not played.issubset({p.player_id for p in payments}):
        raise EconomyError("Completed match participation includes an unpaid player")
    for payment in payments:
        if payment.player_id not in played:
            _refund(payment, plan)
    payments = [p for p in payments if p.status == P.HELD]
    total = sum(p.units for p in payments)
    if total:
        # Settle per payment to preserve bounded ledger deltas and exact audit.
        for payment in payments:
            _post_payment(payment, "settle", K.SETTLE, "tournament_entry_revenue",
                          [(entry_escrow(plan), -payment.units), (plan.beneficiary, payment.units)])
        plan.payments.filter(status=P.HELD).update(status=P.SETTLED, closed_at=timezone.now())
    plan.status = S.SETTLED
    plan.settled_units = total
    plan.closed_at = timezone.now()
    plan.save(update_fields=["status", "settled_units", "closed_at"])
    return plan


@transaction.atomic
def cancel_entries(*, tournament_id, actor_id):
    from tournaments.models import Tournament
    require_pilot(actor_id)
    t = Tournament.objects.select_for_update().get(pk=tournament_id)
    plan = TournamentEntryPlan.objects.select_for_update().filter(tournament=t).first()
    if not plan:
        raise EconomyError("No entry fee plan")
    if not is_manager(actor_id) and (plan.community_funded or plan.organizer_id != actor_id):
        raise EconomyError("Entry fee management authorization required")
    if plan.status == S.CANCELLED:
        return plan
    if (plan.status != S.OPEN or t.is_active or not t.is_archived
            or t.automation_status == "completed"
            or t.matches.exclude(status__in=("completed", "cancelled")).exists()):
        raise EconomyError("Archive the cancelled tournament and close pending matches first")
    _lock_issuer()
    for payment in plan.payments.select_for_update().filter(status__in=(P.HELD, P.ABSENT)).order_by("pk"):
        _refund(payment, plan)
    plan.status = S.CANCELLED
    plan.closed_at = timezone.now()
    plan.save(update_fields=["status", "closed_at"])
    return plan


@transaction.atomic
def cancel_paid_event(*, tournament_id, actor_id):
    """Cancel before start, or refund an already archived cancelled event.

    The prize and fee escrows are released together. A played or running
    event must first be closed through existing sporting administration.
    """
    from tournaments.models import Tournament
    from .models import TournamentPrizePlan
    from .prize_services import cancel_prize
    require_pilot(actor_id)
    t = Tournament.objects.select_for_update().get(pk=tournament_id)
    plan = TournamentEntryPlan.objects.select_for_update().get(tournament=t)
    if not is_manager(actor_id) and (plan.community_funded or plan.organizer_id != actor_id):
        raise EconomyError("Entry fee management authorization required")
    if plan.status == S.CANCELLED:
        return plan
    if plan.status != S.OPEN or t.automation_status == "completed":
        raise EconomyError("A completed event cannot be cancelled")
    if t.is_active and not t.is_archived:
        if t.melee_teams_generated or t.matches.exists():
            raise EconomyError("Close the sporting event before refunding entries")
        t.is_active = False
        t.is_archived = True
        t.save(update_fields=["is_active", "is_archived", "updated_at"])
    prize = TournamentPrizePlan.objects.filter(tournament=t).first()
    if prize and prize.status != prize.Status.CANCELLED:
        cancel_prize(tournament_id=t.pk, actor_id=actor_id)
    return cancel_entries(tournament_id=t.pk, actor_id=actor_id)
