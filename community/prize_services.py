"""Fund at creation, settle only from authoritative final sporting results.

Lock order: tournament -> prize plan -> offer (if needed) -> ledger issuer.
Market prize collection locks order -> offer (refund) -> issuer, never plan.
Reserved prize stock and CB are never available to other purchases or tasks.
"""
from collections import defaultdict
from django.db import transaction
from django.utils import timezone
from .models import LedgerTransaction, MarketOffer, MarketOrder, TournamentPrizePlan, Wallet
from .services import (EconomyError, InsufficientFunds, _amount, _lock_issuer, _post,
                       escrow_wallet, player_wallet, treasury_wallet)
from .task_services import require_pilot
from .market_services import require_manager, available_treasury_units
from .prize_policy import melee_weights, allocate, team_distribution

S = TournamentPrizePlan.Status


def prize_escrow(plan):
    return escrow_wallet(f"prize:{plan.pk}")


def _post_prize(plan, suffix, kind, reason, changes):
    return _post(event_key=f"prize:{plan.pk}:{suffix}", kind=kind, reason=reason,
                 source_type="tournament_prize", source_id=plan.pk, changes=changes)


@transaction.atomic
def reserve_prize(*, tournament, actor_id, funding, pool_units, offer_id=None, offer_revision=None):
    """Call only from the new-tournament creator in its atomic transaction."""
    from tournaments.models import Tournament
    require_pilot(actor_id)
    if funding not in ("wallet", "treasury"):
        raise EconomyError("Invalid prize funding source")
    if funding == "treasury":
        require_manager(actor_id)
    if type(pool_units) is not int or pool_units < 0:
        raise EconomyError("Invalid prize pool")
    t = Tournament.objects.select_for_update().get(pk=tournament.pk)
    if (not t.is_active or t.is_archived or t.melee_teams_generated or t.matches.exists()
            or t.current_round_number not in (0, None)):
        raise EconomyError("Prizes must be funded before the tournament starts")
    if TournamentPrizePlan.objects.filter(tournament=t).exists():
        raise EconomyError("Tournament funding already exists")
    if t.format == "independent_games":
        raise EconomyError("This format does not yet have an official prize podium")
    if not t.is_melee and pool_units:
        # The existing team history only defines authoritative multi-stage
        # podiums for a final-four knockout; fail closed for other scenarios.
        final = t.stages.order_by("-stage_number").first()
        if t.format == "multi_stage" and (not final or final.format != "knockout"):
            raise EconomyError("This team scenario has no authoritative prize podium yet")
    offer = None
    if offer_id:
        if not t.is_melee:
            raise EconomyError("A single sponsor prize needs an individual winner")
        offer = MarketOffer.objects.select_for_update().filter(pk=offer_id).first()
        if (not offer or not offer.sponsor_id or not offer.sponsor.is_active
                or not offer.is_active or not offer.available_quantity
                or (offer.expires_at and offer.expires_at <= timezone.now())
                or offer.updated_at != offer_revision):
            raise EconomyError("Sponsor prize changed or is no longer available. Review its current terms.")
    total = _amount(pool_units + (offer.price_units if offer else 0))
    _lock_issuer()
    payer = treasury_wallet() if funding == "treasury" else player_wallet(actor_id)
    available = available_treasury_units(payer) if funding == "treasury" else payer.balance_units
    if available < total:
        raise InsufficientFunds("Insufficient available CB for the full prize budget. Fund the wallet or Treasury first.")
    plan = TournamentPrizePlan.objects.create(
        tournament=t, organizer_id=actor_id, payer=payer, pool_units=pool_units,
        offer=offer, sponsor_id=offer.sponsor_id if offer else None,
        sponsor_units=offer.price_units if offer else 0,
        sponsor_credit_units=offer.sponsor_credit_units if offer else 0,
        title_snapshot=offer.title if offer else "",
        description_snapshot=offer.description if offer else "",
        sponsor_name_snapshot=offer.sponsor.name if offer else "",
        offer_revision=offer.updated_at if offer else None,
    )
    _post_prize(plan, "reserve", LedgerTransaction.Kind.RESERVE, "tournament_prize_reserve",
                [(payer, -total), (prize_escrow(plan), total)])
    if offer:
        offer.available_quantity -= 1
        offer.save(update_fields=["available_quantity"])
    return plan


def _official_allocations(t, pool):
    from tournaments.models import PlayerTournamentHistory, PlayerTournamentAchievement
    from tournaments.partnership_models import MeleePlayerStats
    from tournaments.player_history import _is_finalized_for_history
    if t.automation_status != "completed" or not _is_finalized_for_history(t):
        return None
    if t.is_melee:
        histories = {h.player_id: h for h in PlayerTournamentHistory.objects.filter(tournament=t)}
        stats = list(MeleePlayerStats.objects.filter(tournament=t))
        if (not stats or set(histories) != {s.player_id for s in stats}
                or sorted(h.melee_final_rank or 0 for h in histories.values()) != list(range(1, len(stats)+1))):
            return None
        winner = next(h.player_id for h in histories.values() if h.melee_final_rank == 1)
        if t.shuffle_players_after_round:
            weights = melee_weights(histories, stats)
            allocations = allocate(pool, weights)
        else:
            weights = {h.player_id: 4-h.melee_final_rank for h in histories.values()
                       if h.melee_final_rank <= 3}
            allocations = allocate(pool, weights)
        return allocations, winner
    groups = defaultdict(lambda: defaultdict(list))
    ranks = {"medal_gold": 1, "medal_silver": 2, "medal_bronze": 3}
    for a in PlayerTournamentAchievement.objects.filter(tournament=t, award_type__in=ranks):
        if a.historical_team_id:
            groups[ranks[a.award_type]][a.historical_team_id].append(a.player_id)
    if not groups.get(1):
        return None
    return team_distribution(pool, {rank: list(teams.items()) for rank, teams in groups.items()}), None


@transaction.atomic
def settle_prize(tournament_id):
    from tournaments.models import Tournament
    from .integration import pilot_config
    config = pilot_config()
    if not config or not TournamentPrizePlan.objects.filter(tournament_id=tournament_id, status=S.RESERVED).exists():
        return None
    t = Tournament.objects.select_for_update().get(pk=tournament_id)
    plan = TournamentPrizePlan.objects.select_for_update().get(tournament=t)
    if plan.status != S.RESERVED:
        return plan
    if plan.policy_version != 1:
        raise EconomyError("Unknown frozen prize policy")
    result = _official_allocations(t, plan.pool_units)
    if result is None:
        return None
    allocations, winner = result
    # Ineligible participants retain sporting results; their CB shares cannot
    # be paid through the member-only pilot and are returned, never reassigned.
    payable = {pid: units for pid, units in allocations.items() if pid in config[0]}
    issue_offer = bool(plan.offer_id and winner in config[0])
    offer = None
    if plan.offer_id and not issue_offer:
        offer = MarketOffer.objects.select_for_update().get(pk=plan.offer_id)
    _lock_issuer()
    refund = plan.pool_units - sum(payable.values())
    if not issue_offer:
        refund += plan.sponsor_units
    changes = [(player_wallet(pid), units) for pid, units in payable.items()]
    if refund:
        changes.append((plan.payer, refund))
    distributed = sum(payable.values()) + refund
    if distributed:
        _post_prize(plan, "settle", LedgerTransaction.Kind.SETTLE, "tournament_prize_settle",
                    [(prize_escrow(plan), -distributed), *changes])
    if issue_offer:
        MarketOrder.objects.create(
            prize_plan=plan, buyer_id=winner, offer_id=plan.offer_id,
            sponsor_id=plan.sponsor_id, sponsor_name_snapshot=plan.sponsor_name_snapshot,
            sponsor_credit_units=plan.sponsor_credit_units, title_snapshot=plan.title_snapshot,
            description_snapshot=plan.description_snapshot, price_units=plan.sponsor_units,
            offer_revision=plan.offer_revision)
    elif offer:
        offer.available_quantity += 1
        offer.save(update_fields=["available_quantity"])
    plan.status = S.SETTLED
    plan.result = {"allocations": {str(pid): units for pid, units in payable.items()},
                   "returned_units": refund, "winner_id": winner,
                   "sponsor_coupon": issue_offer}
    plan.closed_at = timezone.now()
    plan.save(update_fields=["status", "result", "closed_at"])
    return plan


@transaction.atomic
def cancel_prize(*, tournament_id, actor_id):
    """Release a cancelled event after the existing sporting archive action."""
    from tournaments.models import Tournament
    require_manager(actor_id)
    t = Tournament.objects.select_for_update().get(pk=tournament_id)
    plan = TournamentPrizePlan.objects.select_for_update().filter(tournament=t).first()
    if not plan:
        raise EconomyError("No funded prize plan")
    if plan.status == S.CANCELLED:
        return plan
    if (plan.status != S.RESERVED or t.is_active or not t.is_archived
            or t.automation_status == "completed"):
        raise EconomyError("Only an archived, cancelled tournament can release its prize budget")
    if t.matches.exclude(status__in=("completed", "cancelled")).exists():
        raise EconomyError("Close all active or pending matches first")
    offer = MarketOffer.objects.select_for_update().get(pk=plan.offer_id) if plan.offer_id else None
    _lock_issuer()
    _post_prize(plan, "cancel", LedgerTransaction.Kind.REFUND, "tournament_prize_cancel",
                [(prize_escrow(plan), -plan.total_units), (plan.payer, plan.total_units)])
    if offer:
        offer.available_quantity += 1
        offer.save(update_fields=["available_quantity"])
    plan.status = S.CANCELLED
    plan.closed_at = timezone.now()
    plan.save(update_fields=["status", "closed_at"])
    return plan
