"""Single-community pilot Market. Every monetary action posts balanced entries.

Lock order: offer -> issuer for purchases; order -> offer -> issuer for refunds.
All treasury writers serialize through the same issuer lock. Pending orders are
refund liabilities, unavailable for funding tasks or burning.
"""
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import LedgerTransaction, MarketOffer, MarketOrder, TreasuryBurn, Wallet
from .services import (EconomyError, EventConflict, InsufficientFunds, _amount,
                       _lock_issuer, _post, award_reward, player_wallet,
                       treasury_wallet, sponsor_wallet)
from .task_services import require_pilot
from .market_permissions import Role, effective_role

S = MarketOrder.Status


def is_manager(player_id):
    return effective_role(player_id) == Role.MANAGER


def require_manager(player_id):
    if not is_manager(player_id):
        raise EconomyError("Community manager authorization required")


def can_confirm_delivery(player_id):
    """Managers or explicitly authorized QR-only Market operators."""
    return effective_role(player_id) in (Role.MANAGER, Role.OPERATOR)


def require_delivery_permission(player_id):
    if not can_confirm_delivery(player_id):
        raise EconomyError("Market delivery authorization required")


def require_delivery_buyer(actor_id, buyer_id):
    # A limited operator must not attest their own collection.
    if actor_id == buyer_id and not is_manager(actor_id):
        raise EconomyError("Another authorized person must confirm your delivery")


def require_delivery_order(actor_id, order):
    """QR-only operators cannot confirm a collective purchase they funded."""
    if not is_manager(actor_id):
        from .models import CollectiveContribution
        if CollectiveContribution.objects.filter(purchase__order=order, player_id=actor_id).exists():
            raise EconomyError("Another authorized person must confirm your collective collection")


def pending_liability_units():
    return MarketOrder.objects.filter(status=S.PENDING, prize_plan__isnull=True).aggregate(
        total=Sum("price_units"))["total"] or 0


def available_treasury_units(wallet):
    """Call under issuer lock before any treasury spending."""
    wallet.refresh_from_db(fields=["balance_units"])
    return wallet.balance_units - pending_liability_units()


@transaction.atomic
def purchase(*, buyer_id, order_id, offer_id, revision):
    require_pilot(buyer_id)
    offer = MarketOffer.objects.select_for_update().filter(pk=offer_id).first()
    if not offer:
        raise EconomyError("Offer not found")
    _lock_issuer()
    prior = MarketOrder.objects.filter(pk=order_id).first()
    if prior:
        if prior.prize_plan_id or prior.buyer_id != buyer_id or prior.offer_id != offer_id or prior.offer_revision != revision:
            raise EventConflict("Purchase reference already used")
        return prior
    now = timezone.now()
    if offer.updated_at != revision:
        raise EconomyError("Offer changed; review its current terms")
    if not offer.cb_purchase_enabled or not offer.is_active or not offer.available_quantity or (
            offer.expires_at and offer.expires_at <= now) or (
            offer.sponsor_id and not offer.sponsor.is_active):
        raise EconomyError("Offer no longer available")
    units = _amount(offer.price_units)
    award_reward(player_id=buyer_id, reward="initial", source_type="player", source_id=buyer_id)
    order = MarketOrder.objects.create(
        id=order_id, buyer_id=buyer_id, offer=offer, title_snapshot=offer.title,
        description_snapshot=offer.description, price_units=units, offer_revision=revision,
        sponsor_id=offer.sponsor_id,
        sponsor_name_snapshot=offer.sponsor.name if offer.sponsor_id else "",
        sponsor_credit_units=offer.sponsor_credit_units)
    _post(event_key=f"market:{order.pk}:purchase", kind=LedgerTransaction.Kind.TRANSFER,
          reason="market_purchase", source_type="market_order", source_id=order.pk,
          changes=[(player_wallet(buyer_id), -units), (treasury_wallet(), units)])
    offer.available_quantity -= 1
    # Stock movement does not change commercial terms or invalidate other buyers.
    offer.save(update_fields=["available_quantity"])
    return order


@transaction.atomic
def close_order(*, actor_id=None, order_id, action, reason="", expected_buyer_id=None,
                partner_access_id=None, partner_version=None):
    partner = None
    if partner_access_id is not None:
        if actor_id is not None or action != "deliver" or expected_buyer_id is None:
            raise EconomyError("Invalid partner delivery action")
        from .partner_access import require_partner_access
        partner = require_partner_access(partner_access_id, partner_version, lock=True)
    elif action == "deliver" and expected_buyer_id is not None:
        # Only the verified QR redemption service supplies this buyer binding.
        require_delivery_permission(actor_id)
        require_delivery_buyer(actor_id, expected_buyer_id)
    else:
        require_manager(actor_id)
    order = MarketOrder.objects.select_for_update().filter(pk=order_id).first()
    if not order or (partner and order.sponsor_id != partner.sponsor_id):
        raise EconomyError("Order not found")
    if actor_id is not None and action == "deliver":
        require_delivery_order(actor_id, order)
    target = {"deliver": S.DELIVERED, "refund": S.REFUNDED}.get(action)
    if not target:
        raise EconomyError("Unknown order action")
    if expected_buyer_id is not None:
        if action != "deliver" or order.buyer_id != expected_buyer_id:
            raise EconomyError("Invalid collection QR")
        if order.status != S.PENDING:
            raise EconomyError("Order is no longer awaiting delivery")
    if order.status == target:
        return order
    if order.status != S.PENDING:
        raise EconomyError("Order already closed")
    if action == "refund":
        if not reason.strip():
            raise EconomyError("Refund reason required")
        offer = MarketOffer.objects.select_for_update().get(pk=order.offer_id)
    if action == "deliver" and order.sponsor_credit_units and expected_buyer_id is None and not reason.strip():
        raise EconomyError("Manual sponsored delivery requires a reason")
    issuer = _lock_issuer()
    if order.prize_plan_id:
        from .prize_services import prize_escrow, _post_prize
        plan = order.prize_plan
        if plan.status != plan.Status.SETTLED or plan.sponsor_units != order.price_units:
            raise EconomyError("Invalid prize collection")
        _post_prize(plan, "collection", LedgerTransaction.Kind.BURN if action == "deliver" else LedgerTransaction.Kind.REFUND,
                    "tournament_prize_delivery" if action == "deliver" else "tournament_prize_refund",
                    [(prize_escrow(plan), -order.price_units),
                     (issuer if action == "deliver" else plan.payer, order.price_units)])
        if action == "refund":
            offer.available_quantity += 1
            offer.save(update_fields=["available_quantity"])
    elif action == "refund":
        from .models import CollectivePurchase
        collective = CollectivePurchase.objects.filter(order_id=order.pk).first()
        if collective:
            # Funding roster is immutable after checkout; never refund the organizer
            # with other players' money.
            recipients = [(player_wallet(c.player_id), c.units)
                          for c in collective.contributions.all()]
            if sum(units for _, units in recipients) != order.price_units:
                raise EconomyError("Invalid collective refund allocations")
        else:
            recipients = [(player_wallet(order.buyer_id), order.price_units)]
        _post(event_key=f"market:{order.pk}:refund", kind=LedgerTransaction.Kind.REFUND,
              reason="market_refund", source_type="market_order", source_id=order.pk,
              changes=[(treasury_wallet(), -order.price_units), *recipients])
        offer.available_quantity += 1
        offer.save(update_fields=["available_quantity"])
    order.status = target
    order.closed_by_id = actor_id
    order.closed_by_sponsor_id = partner.sponsor_id if partner else None
    order.closed_at = timezone.now()
    order.close_reason = reason[:200]
    order.save(update_fields=["status", "closed_by", "closed_by_sponsor", "closed_at", "close_reason"])
    if target == S.DELIVERED and order.sponsor_credit_units:
        units = _amount(order.sponsor_credit_units)
        _post(event_key=f"market:{order.pk}:sponsor_credit",
              kind=LedgerTransaction.Kind.MINT, reason="sponsor_delivery",
              source_type="market_order", source_id=order.pk,
              changes=[(issuer, -units), (sponsor_wallet(order.sponsor_id), units)])
    return order


@transaction.atomic
def burn_credits(*, actor_id, burn_id, units, reason):
    require_manager(actor_id)
    units = _amount(units)
    reason = reason.strip()
    if not reason or len(reason) > 200:
        raise EconomyError("Burn reason required")
    issuer = _lock_issuer()
    prior = TreasuryBurn.objects.filter(pk=burn_id).first()
    if prior:
        if (prior.actor_id, prior.units, prior.reason) != (actor_id, units, reason):
            raise EventConflict("Burn reference already used")
        return prior
    treasury = treasury_wallet()
    if available_treasury_units(treasury) < units:
        raise InsufficientFunds("Insufficient uncommitted treasury CB")
    burn = TreasuryBurn.objects.create(id=burn_id, actor_id=actor_id, units=units, reason=reason)
    _post(event_key=f"treasury:{burn.pk}:burn", kind=LedgerTransaction.Kind.BURN,
          reason="treasury_burn", source_type="treasury_burn", source_id=burn.pk,
          changes=[(treasury, -units), (issuer, units)])
    return burn


def treasury_summary():
    # One SQL statement for balances; pending liability is a separate read.
    totals = {r["kind"]: r["total"] for r in
              Wallet.objects.values("kind").annotate(total=Sum("balance_units"))}
    treasury = totals.get(Wallet.Kind.TREASURY, 0)
    pending = pending_liability_units()
    return {"outstanding": -totals.get(Wallet.Kind.ISSUER, 0),
            "players": totals.get(Wallet.Kind.PLAYER, 0),
            "sponsors": totals.get(Wallet.Kind.SPONSOR, 0),
            "escrow": totals.get(Wallet.Kind.ESCROW, 0),
            "treasury": treasury, "pending": pending,
            "available": treasury-pending}
