"""Purpose-bound collective Market checkout. No player-to-player transfer.

Lock order: purchase -> session/invitation -> offer -> issuer. Contributions
are immutable; all cancellation/refund paths return funds to original payers.
No stock is promised before fully funded atomic checkout.
"""
from datetime import timedelta
import uuid

from django.conf import settings
from django.db import transaction
from .inventory_services import move_offer_stock
from django.utils import timezone
from invites.models import Invitation, TeamBuildSession
from invites.limits import MAX_GROUP_SIZE
from teams.models import Player

from .models import CollectivePurchase, CollectiveContribution, MarketOffer, MarketOrder, LedgerTransaction
from .services import (EconomyError, _amount, _lock_issuer, _post, award_reward,
                       player_wallet, treasury_wallet, escrow_wallet)
from .task_services import require_pilot

S = CollectivePurchase.Status
K = LedgerTransaction.Kind


def available(offer, revision):
    return (offer.cb_purchase_enabled and offer.collective_enabled and offer.is_active and offer.available_quantity > 0
            and offer.updated_at == revision
            and (not offer.expires_at or offer.expires_at > timezone.now())
            and (not offer.sponsor_id or offer.sponsor.is_active))


def _locked(purchase_id):
    obj = CollectivePurchase.objects.select_for_update().filter(pk=purchase_id).first()
    if obj is None:
        raise EconomyError("Collective purchase not found")
    return obj


def _roster(session):
    return set(session.accepted_players.values_list("pk", flat=True)) | {session.creator_id}


def _escrow(purchase):
    return escrow_wallet(f"collective:{purchase.pk}")


@transaction.atomic
def start_purchase(*, actor_id, purchase_id, offer_id, revision, recipients):
    config = require_pilot(actor_id)
    ids = set(recipients)
    if not 1 <= len(ids) < MAX_GROUP_SIZE or len(ids) != len(recipients) or actor_id in ids or not ids <= config[0]:
        raise EconomyError(f"Choose 1–{MAX_GROUP_SIZE - 1} eligible teammates")
    if set(Player.objects.filter(pk__in=ids).values_list("pk", flat=True)) != ids:
        raise EconomyError("Unknown teammate")
    offer = MarketOffer.objects.select_for_update().filter(pk=offer_id).first()
    prior = CollectivePurchase.objects.filter(pk=purchase_id).select_related("session").first()
    if prior:
        if (prior.session.creator_id != actor_id or prior.offer_id != offer_id or prior.offer_revision != revision
                or set(prior.session.invitations.values_list("recipient_id", flat=True)) != ids):
            raise EconomyError("Purchase reference already used")
        return prior, []
    if not offer or not available(offer, revision):
        raise EconomyError("Offer is no longer available for collective purchase")
    if offer.price_units < len(ids) + 1:
        raise EconomyError("Price too small for this many contributors")
    deadline = timezone.now() + timedelta(hours=24)
    if offer.expires_at:
        deadline = min(deadline, offer.expires_at)
    session = TeamBuildSession.objects.create(
        creator_id=actor_id, build_type=TeamBuildSession.BUILD_TYPE_PURCHASE,
        target_size=len(ids) + 1, include_creator=True, proposed_team_name=offer.title)
    purchase = CollectivePurchase.objects.create(
        id=purchase_id, offer=offer, session=session, title_snapshot=offer.title,
        description_snapshot=offer.description, price_units=offer.price_units,
        offer_revision=revision, deadline=deadline)
    invites = [Invitation.objects.create(
        invite_type=Invitation.INVITE_TYPE_TEAM, sender_id=actor_id, recipient_id=pid,
        session=session, expires_at=deadline,
        message=f"Collective purchase: {offer.title}. Accepting does not spend CB."[:200])
        for pid in sorted(ids)]
    return purchase, invites


def _cancel_locked(purchase, session):
    if purchase.status != S.OPEN:
        return purchase
    rows = list(purchase.contributions.all())
    if rows:
        _lock_issuer()
        total = sum(row.units for row in rows)
        _post(event_key=f"collective:{purchase.pk}:cancel", kind=K.REFUND,
              reason="collective_cancel", source_type="collective_purchase", source_id=purchase.pk,
              changes=[(_escrow(purchase), -total),
                       *((player_wallet(row.player_id), row.units) for row in rows)])
    purchase.status = S.CANCELLED
    purchase.save(update_fields=["status"])
    session.status = TeamBuildSession.SESSION_CANCELLED
    session.save(update_fields=["status"])
    session.invitations.filter(status=Invitation.STATUS_PENDING).update(
        status=Invitation.STATUS_EXPIRED, responded_at=timezone.now())
    return purchase


@transaction.atomic
def respond_invite(*, token, actor_id, accept):
    require_pilot(actor_id)
    purchase_id = CollectivePurchase.objects.filter(session__invitations__token=token).values_list("pk", flat=True).first()
    purchase = _locked(purchase_id)
    session = TeamBuildSession.objects.select_for_update().get(pk=purchase.session_id)
    inv = Invitation.objects.select_for_update().get(session=session, token=token)
    if (purchase.status != S.OPEN or session.status != TeamBuildSession.SESSION_OPEN
            or inv.recipient_id != actor_id or not inv.is_pending or purchase.deadline <= timezone.now()):
        raise EconomyError("Invitation is no longer available")
    if accept:
        inv.accept()
        session.accepted_players.add(actor_id)
        if session.is_ready:
            session.status = TeamBuildSession.SESSION_COMPLETE
            session.completed_at = timezone.now()
            session.save(update_fields=["status", "completed_at"])
    else:
        inv.reject()
        _cancel_locked(purchase, session)
    return purchase, inv


@transaction.atomic
def contribute(*, purchase_id, actor_id, units):
    require_pilot(actor_id)
    units = _amount(units)
    purchase = _locked(purchase_id)
    session = TeamBuildSession.objects.select_for_update().get(pk=purchase.session_id)
    roster = _roster(session)
    if actor_id not in roster:
        raise EconomyError("Only confirmed teammates may contribute")
    prior = purchase.contributions.filter(player_id=actor_id).first()
    if prior:
        if purchase.status == S.CANCELLED:
            raise EconomyError("Collective purchase was cancelled and funds returned")
        if prior.units != units:
            raise EconomyError("Contribution already confirmed")
        return purchase
    if (purchase.status != S.OPEN or purchase.deadline <= timezone.now()
            or session.status != TeamBuildSession.SESSION_COMPLETE or len(roster) != session.target_size):
        raise EconomyError("Wait for the whole team to accept")
    offer = MarketOffer.objects.select_for_update().get(pk=purchase.offer_id)
    if not available(offer, purchase.offer_revision):
        raise EconomyError("Offer changed or sold out. Cancel to recover contributions.")
    rows = list(purchase.contributions.all())
    remaining = purchase.price_units - sum(row.units for row in rows)
    others = len(roster) - len(rows) - 1
    if units > remaining - others or (others == 0 and units != remaining):
        raise EconomyError("Choose an amount that leaves at least 0.001 CB for each remaining teammate; the last payment must complete the total.")
    _lock_issuer()
    award_reward(player_id=actor_id, reward="initial", source_type="player", source_id=actor_id)
    _post(event_key=f"collective:{purchase.pk}:contribute:{actor_id}", kind=K.RESERVE,
          reason="collective_reserve", source_type="collective_purchase", source_id=purchase.pk,
          changes=[(player_wallet(actor_id), -units), (_escrow(purchase), units)])
    CollectiveContribution.objects.create(purchase=purchase, player_id=actor_id, units=units)
    if others == 0:
        order = MarketOrder.objects.create(
            id=uuid.uuid4(), buyer_id=session.creator_id, offer=offer,
            title_snapshot=purchase.title_snapshot, description_snapshot=purchase.description_snapshot,
            price_units=purchase.price_units, offer_revision=purchase.offer_revision,
            sponsor_id=offer.sponsor_id, sponsor_name_snapshot=offer.sponsor.name if offer.sponsor_id else "",
            sponsor_credit_units=offer.sponsor_credit_units)
        _post(event_key=f"collective:{purchase.pk}:checkout", kind=K.SETTLE,
              reason="collective_checkout", source_type="collective_purchase", source_id=purchase.pk,
              changes=[(_escrow(purchase), -purchase.price_units), (treasury_wallet(), purchase.price_units)])
        move_offer_stock(offer, -1, reason="collective", reference=order.pk)
        purchase.order = order
        purchase.status = S.PURCHASED
        purchase.save(update_fields=["order", "status"])
    return purchase


@transaction.atomic
def cancel(*, purchase_id, actor_id=None):
    purchase = _locked(purchase_id)
    session = TeamBuildSession.objects.select_for_update().get(pk=purchase.session_id)
    if actor_id is None:
        if purchase.deadline > timezone.now():
            raise EconomyError("Purchase has not expired")
    elif actor_id != session.creator_id and actor_id not in _roster(session):
        raise EconomyError("Only confirmed teammates may cancel")
    if purchase.status == S.PURCHASED:
        raise EconomyError("Completed purchases use the existing Market refund workflow")
    return _cancel_locked(purchase, session)


def expire_purchases(limit=30):
    if not getattr(settings, "COMMUNITY_ECONOMY_ENABLED", False):
        return 0
    ids = list(CollectivePurchase.objects.filter(status=S.OPEN, deadline__lte=timezone.now())
               .order_by("deadline").values_list("pk", flat=True)[:limit])
    count = 0
    for pk in ids:
        try:
            cancel(purchase_id=pk)
            count += 1
        except EconomyError:
            # A concurrent checkout may already have completed the purchase.
            if CollectivePurchase.objects.filter(pk=pk, status=S.OPEN).exists():
                raise
    return count
