"""Issue a personal network-wide privilege; no commercial purchase or merchant ledger.

The rollout gate is owned by the Market Manager.
Use the existing issuer lock for policy publication and issuance serialization.
"""
import uuid
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from .models import DiscountPass, DiscountPolicy, LedgerTransaction, MarketOffer
from .services import (EconomyError, EventConflict, _amount, _lock_issuer, _post,
                       player_wallet, require_enabled)
from .task_services import require_pilot
from . import discount_rollout


def issuance_enabled(*, player_id=None, sponsor_id=None, rollout=None):
    return discount_rollout.allowed(rollout or discount_rollout.state(),
                                    player_id=player_id, sponsor_id=sponsor_id)


def pass_usage(queryset):
    """Read-only usage counts; QR and remote confirmations share these records."""
    return queryset.annotate(confirmed_uses=Count("qr_tokens",
        filter=Q(qr_tokens__redeemed_at__isnull=False)))


def active_pass_filter(now):
    return Q(issued_at__lte=now, expires_at__gt=now) & (
        Q(max_uses__isnull=True) | Q(confirmed_uses__lt=F("max_uses")))


def active_passes(queryset, now):
    return pass_usage(queryset).filter(active_pass_filter(now))


def remaining_total(privilege, count):
    return None if privilege.max_uses is None else max(0, privilege.max_uses - count)


def current_policies():
    # Three fixed tiers, latest revision including disabled policies.
    return [(label, DiscountPolicy.objects.filter(tier=tier).first())
            for tier, label in DiscountPolicy.Tier.choices]


def discount_offers(at=None):
    now = at or timezone.now()
    return MarketOffer.objects.filter(is_active=True, available_quantity__gt=0,
        euro_price__isnull=False).filter(
        Q(bronze_price__isnull=False) | Q(silver_price__isnull=False) | Q(gold_price__isnull=False)
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now)).filter(
        Q(sponsor__isnull=True) | Q(sponsor__is_active=True)).select_related("sponsor")


def redeemable_discount_offers(at=None, *, rollout=None):
    """Internal Market Manager or an external provider with enabled Staff PIN."""
    external = Q(sponsor__partner_access__isnull=False) & ~Q(sponsor__partner_access__pin_hash="") & (
        Q(reservation_required=False) | Q(sponsor__messaging_representative__isnull=False))
    internal = Q(sponsor__isnull=True)
    if rollout is not None and rollout.mode == discount_rollout.Mode.TESTING:
        external &= Q(sponsor_id__in=rollout.sponsor_ids)
        if not rollout.internal_testing:
            return discount_offers(at).filter(external)
    return discount_offers(at).filter(external | internal)


@transaction.atomic
def publish_policy(*, actor_id, tier, cost_units, duration_days, max_uses,
                   max_uses_per_partner, enabled):
    from .market_services import require_manager
    require_pilot(actor_id)
    require_manager(actor_id)
    _lock_issuer()
    _amount(cost_units)
    if tier not in DiscountPolicy.Tier.values or type(duration_days) is not int or not 1 <= duration_days <= 36500:
        raise EconomyError("Invalid discount policy")
    if any(v is not None and (type(v) is not int or not 1 <= v <= 2147483647)
           for v in (max_uses, max_uses_per_partner)) or type(enabled) is not bool:
        raise EconomyError("Invalid usage limits")
    return DiscountPolicy.objects.create(tier=tier, cost_units=cost_units,
        duration_days=duration_days, max_uses=max_uses,
        max_uses_per_partner=max_uses_per_partner, enabled=enabled, created_by_id=actor_id)


@transaction.atomic
def issue_pass(*, player_id, pass_id, policy_id):
    require_enabled()
    require_pilot(player_id)
    try:
        pass_id = uuid.UUID(str(pass_id))
    except (ValueError, TypeError, AttributeError):
        raise EconomyError("Invalid privilege reference")
    if type(policy_id) is not int or policy_id <= 0:
        raise EconomyError("Invalid policy reference")
    rollout = discount_rollout.state(lock=True)
    issuer = _lock_issuer()
    prior = DiscountPass.objects.filter(pk=pass_id).first()
    if prior:
        if prior.player_id != player_id or prior.policy_id != policy_id:
            raise EventConflict("Privilege reference already used")
        if not LedgerTransaction.objects.filter(event_key=f"discount:{pass_id}:issue",
                kind=LedgerTransaction.Kind.BURN, source_type="discount_pass").exists():
            raise EconomyError("Incomplete privilege record")
        return prior
    discount_rollout.require_access(rollout, player_id=player_id)
    policy = DiscountPolicy.objects.filter(pk=policy_id).first()
    if not policy or not policy.enabled or DiscountPolicy.objects.filter(tier=policy.tier).first().pk != policy.pk:
        raise EconomyError("Privilege terms changed. Review the current policy.")
    if not 1 <= policy.duration_days <= 36500:
        raise EconomyError("Invalid privilege duration")
    now = timezone.now()
    # Each explicitly confirmed activation has an independent pass ID.
    # The issuer lock, event key and wallet posting still serialize and deduplicate issuance.
    # Do not issue into an empty network for this tier.
    if not redeemable_discount_offers(now, rollout=rollout).filter(**{f"{policy.tier}_price__isnull": False}).exists():
        raise EconomyError("No current offers at authorized partners for this privilege")
    units = _amount(policy.cost_units)
    wallet = player_wallet(player_id)
    privilege = DiscountPass.objects.create(id=pass_id, player_id=player_id, policy=policy,
        tier=policy.tier, cost_units=units, duration_days=policy.duration_days,
        max_uses=policy.max_uses, max_uses_per_partner=policy.max_uses_per_partner,
        issued_at=now, expires_at=now+timedelta(days=policy.duration_days))
    _post(event_key=f"discount:{pass_id}:issue", kind=LedgerTransaction.Kind.BURN,
          reason="discount_pass_activation", source_type="discount_pass", source_id=pass_id,
          changes=[(wallet, -units), (issuer, units)])
    return privilege
