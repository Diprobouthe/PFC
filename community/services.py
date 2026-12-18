"""Server-side accounting primitives. No public endpoints or automatic hooks.

All values are integer milli-credits. Entries sum to zero, including the
issuer's negative liability. The wallet balance is a transactional cache.
Callers must authenticate and authorize the underlying event before posting.
"""
import hashlib
import json
from collections import defaultdict

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import LedgerEntry, LedgerTransaction, RewardPolicy, Wallet

UNITS_PER_CREDIT = 1000
MAX_UNITS = 2**63 - 1
REWARD_FIELDS = {
    "initial": "initial_units",
    "presence": "presence_units",
    "friendly_participation": "friendly_participation_units",
    "friendly_initiation": "friendly_initiation_units",
    "result_submission": "result_submission_units",
    "result_validation": "result_validation_units",
    "training": "training_units",
    "crowd_report": "crowd_report_units",
    "third_party_score": "third_party_score_units",
    "super_melee": "super_melee_units",
    "delegated_training": "delegated_training_units",
}


class EconomyError(ValueError):
    pass


class EconomyDisabled(EconomyError):
    pass


class InsufficientFunds(EconomyError):
    pass


class EventConflict(EconomyError):
    pass


def require_enabled():
    if not getattr(settings, "COMMUNITY_ECONOMY_ENABLED", False):
        raise EconomyDisabled("Community economy is disabled")


def _amount(units):
    if type(units) is not int or not 0 < units <= MAX_UNITS:
        raise EconomyError("Use a positive integer amount in milli-credits")
    return units


def _wallet(key, kind, player_id=None):
    require_enabled()
    wallet, _ = Wallet.objects.get_or_create(
        key=key, defaults={"kind": kind, "player_id": player_id},
    )
    if wallet.kind != kind or wallet.player_id != player_id or wallet.sponsor_id is not None:
        raise EconomyError("Wallet identity mismatch")
    return wallet


def player_wallet(player_id):
    return _wallet(f"player:{player_id}", Wallet.Kind.PLAYER, player_id)


def sponsor_wallet(sponsor_id):
    """Provision or retrieve a zero-opening-balance Sponsor wallet.

    Provisioning is identity setup, not an economic event, and is allowed
    while the economy is disabled. Verified delivery credits and restricted
    outgoing community contributions may post to these wallets.
    """
    if sponsor_id is None:
        raise EconomyError("Sponsor identity required")
    wallet, _ = Wallet.objects.get_or_create(
        key=f"sponsor:{sponsor_id}",
        defaults={"kind": Wallet.Kind.SPONSOR, "sponsor_id": sponsor_id},
    )
    if (wallet.kind != Wallet.Kind.SPONSOR or wallet.sponsor_id != sponsor_id
            or wallet.player_id is not None):
        raise EconomyError("Wallet identity mismatch")
    return wallet


def issuer_wallet():
    return _wallet("issuer", Wallet.Kind.ISSUER)


def treasury_wallet():
    return _wallet("treasury:pilot", Wallet.Kind.TREASURY)


def escrow_wallet(task_id):
    if not task_id or len(str(task_id)) > 90:
        raise EconomyError("Invalid escrow reference")
    return _wallet(f"escrow:{task_id}", Wallet.Kind.ESCROW)


def active_policy(at=None):
    policy = RewardPolicy.objects.filter(
        effective_at__lte=at or timezone.now()
    ).first()
    if policy is None:
        raise EconomyError("No effective reward policy")
    return policy


def _lock_issuer():
    issuer = issuer_wallet()
    return Wallet.objects.select_for_update().get(pk=issuer.pk)


def _existing(event_key, fingerprint):
    prior = LedgerTransaction.objects.filter(event_key=event_key).first()
    if prior and prior.fingerprint != fingerprint:
        raise EventConflict("Event key was already used with different terms")
    return prior


@transaction.atomic
def _post(*, event_key, kind, reason, source_type, source_id, changes,
          policy=None, reverses=None):
    """Post one balanced transaction; serialize through the issuer lock.

    The issuer lock is a deliberately simple global writer lock for the
    small pilot; it also makes disjoint-wallet duplicate keys safe.
    """
    require_enabled()
    if not event_key or len(event_key) > 200:
        raise EconomyError("Invalid event key")
    if not reason or len(reason) > 80 or not source_type or len(source_type) > 80:
        raise EconomyError("Invalid event metadata")
    source_id = str(source_id)
    if not source_id or len(source_id) > 100:
        raise EconomyError("Invalid source id")
    if kind not in LedgerTransaction.Kind.values:
        raise EconomyError("Invalid transaction kind")
    merged = defaultdict(int)
    for wallet, delta in changes:
        if type(delta) is not int or abs(delta) > MAX_UNITS:
            raise EconomyError("Invalid ledger delta")
        merged[wallet.pk] += delta
    merged = {pk: delta for pk, delta in merged.items() if delta}
    if len(merged) < 2 or sum(merged.values()) or any(
        abs(delta) > MAX_UNITS for delta in merged.values()
    ):
        raise EconomyError("Unbalanced or empty transaction")
    terms = [kind, reason, source_type, source_id,
             policy.pk if policy else None, str(reverses.pk) if reverses else None,
             sorted((str(pk), delta) for pk, delta in merged.items())]
    fingerprint = hashlib.sha256(
        json.dumps(terms, separators=(",", ":")).encode()
    ).hexdigest()

    # Lock issuer first in every transaction, then the remaining wallets.
    issuer = _lock_issuer()
    prior = _existing(event_key, fingerprint)
    if prior:
        return prior
    wallets = {w.pk: w for w in Wallet.objects.select_for_update()
               .filter(pk__in=merged).order_by("pk")}
    if len(wallets) != len(merged):
        raise EconomyError("Unknown wallet")
    # Sponsor wallets accept verified delivery credits and one-way treasury
    # contributions only. All other transfers, reversals and spending stay blocked.
    sponsor_wallets = [w for w in wallets.values() if w.kind == Wallet.Kind.SPONSOR]
    if sponsor_wallets and reason == "treasury_contribution":
        sponsor = sponsor_wallets[0]
        if (len(sponsor_wallets) != 1 or len(wallets) != 2 or
                kind != LedgerTransaction.Kind.TRANSFER or
                source_type != "treasury_contribution" or policy is not None or
                reverses is not None or event_key != f"treasury:contribution:{source_id}" or
                merged[sponsor.pk] >= 0 or not any(
                    w.kind == Wallet.Kind.TREASURY and w.key == "treasury:pilot" and
                    merged[w.pk] == -merged[sponsor.pk] for w in wallets.values())):
            raise EconomyError("Invalid sponsor contribution")
    elif sponsor_wallets and reason == "sponsor_player_grant":
        from .models import SponsorGrant, SponsorAccess
        sponsor = sponsor_wallets[0]
        grant = SponsorGrant.objects.filter(pk=source_id, sponsor_id=sponsor.sponsor_id,
                                            purpose=SponsorGrant.Purpose.GENERAL).first()
        if (len(sponsor_wallets) != 1 or len(wallets) != 2 or not grant or
                kind != LedgerTransaction.Kind.TRANSFER or source_type != "sponsor_grant" or
                policy is not None or reverses is not None or event_key != f"sponsor:grant:{source_id}" or
                not SponsorAccess.objects.filter(sponsor_id=sponsor.sponsor_id, sponsor__is_active=True,
                    player_sponsorship_enabled=True).exclude(owner_pin_hash="").exclude(pin_hash="").exists() or
                merged[sponsor.pk] != -grant.units or not any(
                    w.kind == Wallet.Kind.PLAYER and w.player_id == grant.player_id and
                    merged[w.pk] == grant.units for w in wallets.values())):
            raise EconomyError("Invalid sponsor player grant")
    elif sponsor_wallets:
        if (len(sponsor_wallets) != 1 or len(wallets) != 2 or
                kind != LedgerTransaction.Kind.MINT or reason != "sponsor_delivery"
                or source_type != "market_order" or policy is not None or reverses is not None
                or event_key != f"market:{source_id}:sponsor_credit"):
            raise EconomyError("Sponsor transactions are not enabled")
        from .models import MarketOrder
        sponsor = sponsor_wallets[0]
        order = MarketOrder.objects.filter(pk=source_id, status=MarketOrder.Status.DELIVERED,
            sponsor_id=sponsor.sponsor_id, sponsor_credit_units__gt=0).first()
        if (not order or issuer.pk not in wallets or
                merged[sponsor.pk] != order.sponsor_credit_units or
                merged[issuer.pk] != -order.sponsor_credit_units or
                not order.closed_at or
                (order.closed_by_id is None and order.closed_by_sponsor_id is None)):
            raise EconomyError("Invalid sponsor delivery credit")
    if source_type == "discount_pass" or reason == "discount_pass_activation":
        from .models import DiscountPass
        privilege = DiscountPass.objects.filter(pk=source_id).first()
        if (not privilege or kind != LedgerTransaction.Kind.BURN or
                source_type != "discount_pass" or reason != "discount_pass_activation" or
                event_key != f"discount:{source_id}:issue" or policy is not None or reverses is not None or
                len(wallets) != 2 or merged.get(issuer.pk) != privilege.cost_units or
                not any(w.kind == Wallet.Kind.PLAYER and w.player_id == privilege.player_id and
                        merged[w.pk] == -privilege.cost_units for w in wallets.values())):
            raise EconomyError("Invalid discount privilege activation")
    for pk, delta in merged.items():
        w = wallets[pk]
        new_balance = w.balance_units + delta
        if abs(new_balance) > MAX_UNITS:
            raise EconomyError("Wallet capacity exceeded")
        if w.kind != Wallet.Kind.ISSUER and new_balance < 0:
            raise InsufficientFunds("Insufficient available CB")
        if w.kind == Wallet.Kind.ISSUER and new_balance > 0:
            raise EconomyError("Cannot burn more CB than issued")
        w.balance_units = new_balance
    posted = LedgerTransaction.objects.create(
        event_key=event_key, fingerprint=fingerprint, kind=kind, reason=reason,
        source_type=source_type, source_id=source_id, policy=policy,
        reverses=reverses,
    )
    LedgerEntry.objects.bulk_create([
        LedgerEntry(transaction=posted, wallet=wallets[pk], delta_units=delta)
        for pk, delta in merged.items()
    ])
    Wallet.objects.bulk_update(list(wallets.values()), ["balance_units"])
    return posted


@transaction.atomic
def award_reward(*, player_id, reward, source_type, source_id, at=None, daily_key=None):
    """One award per player, reward type and canonical source.

    Integrations must use the authoritative server-derived local date for
    daily awards and the persisted game/session ID for completed activities.
    No client input may call this service directly.
    """
    require_enabled()
    if reward not in REWARD_FIELDS:
        raise EconomyError("Unknown reward type")
    if reward == "initial":
        source_type, source_id = "player", player_id
    if daily_key is not None:
        if reward not in {'presence', 'training'} or len(str(daily_key)) != 10:
            raise EconomyError('Invalid daily reward key')
        event_key = f'reward:{reward}:{player_id}:day:{daily_key}'
    else:
        event_key = f"reward:{reward}:{player_id}:{source_type}:{source_id}"
    # A retry after a policy change must retain the original amount.
    issuer = _lock_issuer()
    prior = LedgerTransaction.objects.filter(event_key=event_key).first()
    if prior:
        return prior
    policy = active_policy(at)
    units = getattr(policy, REWARD_FIELDS[reward])
    if not units:
        return None
    wallet = player_wallet(player_id)
    return _post(
        event_key=event_key, kind=LedgerTransaction.Kind.MINT, reason=reward,
        source_type=source_type, source_id=source_id, policy=policy,
        changes=[(issuer, -_amount(units)), (wallet, units)],
    )


@transaction.atomic
def reserve_task(*, task_id, player_id, units, treasury_funded=False):
    """Reserve one budget per task. Task authorization lives in the future app."""
    require_enabled()
    units = _amount(units)
    _lock_issuer()
    if treasury_funded:
        from .market_services import require_manager, available_treasury_units
        require_manager(player_id)
        payer = treasury_wallet()
        if available_treasury_units(payer) < units:
            raise InsufficientFunds("Insufficient uncommitted treasury CB")
    else:
        payer = player_wallet(player_id)
    escrow = escrow_wallet(task_id)
    return _post(
        event_key=f"task:{task_id}:reserve", kind=LedgerTransaction.Kind.RESERVE,
        reason="task_reserve", source_type="task", source_id=task_id,
        changes=[(payer, -units), (escrow, units)],
    )


def _reservation(task_id):
    reserved = LedgerTransaction.objects.filter(
        event_key=f"task:{task_id}:reserve", kind=LedgerTransaction.Kind.RESERVE,
    ).first()
    if reserved is None:
        raise EconomyError("Task has no reservation")
    debit = reserved.entries.get(delta_units__lt=0)
    return debit.wallet, -debit.delta_units


@transaction.atomic
def settle_task(*, task_id, recipient_units, bonus_bps, policy=None):
    """Pay the full reserved budget once, plus a minted community dividend.

    recipient_units maps authenticated participant Player IDs to integer units.
    The future task service must freeze recipients and bonus terms at creation,
    and only call this after validation by the authorized actor.
    """
    require_enabled()
    if type(bonus_bps) is not int or not 0 <= bonus_bps <= 10000:
        raise EconomyError("Invalid bonus rate")
    _lock_issuer()
    payer, budget = _reservation(task_id)
    allocations = [(pid, _amount(units)) for pid, units in recipient_units.items()]
    if not allocations or sum(units for _, units in allocations) != budget:
        raise EconomyError("Allocations must exhaust the task budget")
    # Same event key for refund and settlement: exactly one terminal action.
    changes = [(escrow_wallet(task_id), -budget)]
    changes.extend((player_wallet(pid), units) for pid, units in allocations)
    bonus = budget * bonus_bps // 10000
    if bonus:
        if payer.kind != Wallet.Kind.PLAYER:
            raise EconomyError("Community-funded tasks cannot mint a dividend")
        # Preserve the fingerprint of already settled legacy tasks on exact
        # replay; never redirect or rewrite a historical ledger entry.
        prior = LedgerTransaction.objects.filter(event_key=f"task:{task_id}:close").first()
        if (prior and prior.kind == LedgerTransaction.Kind.SETTLE and
                not prior.entries.filter(wallet__key="treasury:pilot", delta_units__gt=0).exists()):
            recipient = payer
        else:
            recipient = treasury_wallet()
        changes += [(issuer_wallet(), -bonus), (recipient, bonus)]
    return _post(
        event_key=f"task:{task_id}:close", kind=LedgerTransaction.Kind.SETTLE,
        reason=f"task_settle:{bonus_bps}", source_type="task", source_id=task_id,
        changes=changes, policy=policy,
    )


@transaction.atomic
def refund_task(*, task_id):
    require_enabled()
    _lock_issuer()
    payer, budget = _reservation(task_id)
    return _post(
        event_key=f"task:{task_id}:close", kind=LedgerTransaction.Kind.REFUND,
        reason="task_refund", source_type="task", source_id=task_id,
        changes=[(escrow_wallet(task_id), -budget), (payer, budget)],
    )


@transaction.atomic
def reverse_transaction(*, transaction_id, reason):
    """Compensating entry; no deletes. Fails if funds have already been spent.

    Do not reopen task lifecycle by reversing its financial records here.
    Task settlement corrections need a separate lifecycle-aware workflow.
    """
    require_enabled()
    original = LedgerTransaction.objects.get(pk=transaction_id)
    if original.source_type in {"market_order", "treasury_burn", "treasury_contribution", "tournament_prize", "tournament_entry", "collective_purchase", "sponsor_grant", "discount_pass"}:
        raise EconomyError("Use the lifecycle-aware market refund workflow")
    if original.kind not in (LedgerTransaction.Kind.MINT,
                             LedgerTransaction.Kind.TRANSFER,
                             LedgerTransaction.Kind.BURN):
        raise EconomyError("Use a lifecycle-aware task correction")
    return _post(
        event_key=f"reverse:{original.pk}", kind=LedgerTransaction.Kind.REVERSAL,
        reason=reason, source_type="ledger", source_id=original.pk,
        changes=[(e.wallet, -e.delta_units) for e in original.entries.all()],
        reverses=original,
    )
