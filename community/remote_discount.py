"""Coupon reservations in PFC Messaging; no booking payments or ledger transfers."""
from datetime import timedelta
import logging

from django.db import transaction
from django.utils import timezone
from invites.models import Invitation

from . import discount_redemption as qr, discount_rollout
from .discount_services import active_passes
from .models import DiscountPass, DiscountQR, MarketOffer, RemoteDiscountRequest, Sponsor, SponsorAccess
from .services import EconomyError
from .task_services import require_pilot

S = RemoteDiscountRequest.Status
REQUEST_HOURS = 24
logger = logging.getLogger(__name__)


def _notify(invitation):
    from invites.views import _push
    try:
        _push(f"player_{invitation.recipient_id}", "invite.received", {
            "invite_id": invitation.pk, "token": str(invitation.token),
            "invite_type": invitation.invite_type, "sender_name": invitation.sender.name,
            "sender_id": invitation.sender_id, "message": invitation.message,
            "play_time": None, "play_court": None,
        })
    except Exception:
        logger.exception("Could not send coupon message notification")



def _check_offer(offer, privilege, sponsor, now):
    if (not offer or not sponsor.is_active or not offer.reservation_required or not offer.is_active
            or not offer.available_quantity or offer.euro_price is None
            or (offer.expires_at and offer.expires_at <= now)):
        raise EconomyError("Reservation offer is no longer available")
    price = getattr(offer, f"{privilege.tier}_price")
    if price is None or price <= 0 or price >= offer.euro_price:
        raise EconomyError("No current discount price for this privilege")
    if not privilege.issued_at <= now < privilege.expires_at:
        raise EconomyError("No valid privilege")
    require_pilot(privilege.player_id)
    if 0 in qr.remaining(privilege, sponsor.pk):
        raise EconomyError("No remaining uses at this partner")
    return price


def available_pass_options(*, player_id, offer, now):
    """Read-only choice list; create_request revalidates the selected pass under locks."""
    sponsor = offer.sponsor
    rollout = discount_rollout.state()
    if (not sponsor.messaging_representative_id or sponsor.messaging_representative_id == player_id
            or not discount_rollout.allowed(rollout, player_id=player_id, sponsor_id=sponsor.pk)
            or not SponsorAccess.objects.filter(sponsor=sponsor).exclude(pin_hash="").exists()):
        return []
    choices = []
    for privilege in active_passes(DiscountPass.objects.filter(player_id=player_id), now):
        try:
            price = _check_offer(offer, privilege, sponsor, now)
            qr.require_no_remote(privilege, now)
        except EconomyError:
            continue
        choices.append({"pass": privilege, "price": price, "remaining": qr.remaining(privilege, sponsor.pk)[0]})
    return choices


def _access(sponsor_id):
    access = SponsorAccess.objects.select_for_update().filter(sponsor_id=sponsor_id).first()
    if not access or not access.pin_hash:
        raise EconomyError("Business access is not authorized")


@transaction.atomic
def create_request(*, player_id, pass_id, offer_id, request_id, terms, expected_price):
    terms = terms.strip()
    if not terms or len(terms) > 500:
        raise EconomyError("Enter the agreed reservation details (1–500 characters)")
    rollout = qr.require_gate(lock=True, player_id=player_id)
    sponsor_id = MarketOffer.objects.filter(pk=offer_id).values_list("sponsor_id", flat=True).first()
    if sponsor_id is None:
        raise EconomyError("Offer is not a business reservation")
    _access(sponsor_id)
    privilege = DiscountPass.objects.select_for_update().filter(pk=pass_id, player_id=player_id).first()
    if not privilege:
        raise EconomyError("No valid privilege")
    previous = RemoteDiscountRequest.objects.filter(pk=request_id).first()
    if previous:
        if previous.privilege_id == privilege.pk and previous.offer_id == offer_id and previous.terms == terms and previous.final_price == expected_price:
            return previous
        raise EconomyError("Request identifier was already used")
    sponsor = Sponsor.objects.select_for_update().get(pk=sponsor_id)
    offer = MarketOffer.objects.select_for_update().filter(pk=offer_id, sponsor_id=sponsor_id).first()
    now = timezone.now()
    discount_rollout.require_access(rollout, player_id=player_id, sponsor_id=sponsor_id)
    price = _check_offer(offer, privilege, sponsor, now)
    if expected_price != price:
        raise EconomyError("Discount price changed; review the offer")
    representative = sponsor.messaging_representative_id
    if not representative or representative == player_id:
        raise EconomyError("An independent business representative is required")
    privilege.remote_requests.filter(status=S.PENDING, expires_at__lte=now).update(status=S.EXPIRED, resolved_at=now)
    qr.require_no_remote(privilege, now)
    # A pass has one active presentation; supersede any outstanding QR before reserving it.
    privilege.qr_tokens.filter(invalidated_at__isnull=True, redeemed_at__isnull=True).update(invalidated_at=now)
    expiry = min(privilege.expires_at, now + timedelta(hours=REQUEST_HOURS), offer.expires_at or privilege.expires_at)
    invitation = Invitation.objects.create(sender_id=player_id, recipient_id=representative,
        invite_type=Invitation.INVITE_TYPE_MESSAGE, message=f"Coupon reservation: {sponsor.name} — {offer.title}"[:200])
    item = RemoteDiscountRequest.objects.create(id=request_id, privilege=privilege, sponsor=sponsor,
        offer=offer, invitation=invitation, terms=terms, final_price=price, expires_at=expiry)
    transaction.on_commit(lambda: _notify(invitation))
    return item


@transaction.atomic
def respond(*, request_id, actor_id, action):
    if action not in ("accept", "decline", "cancel"):
        raise EconomyError("Invalid request action")
    reference = RemoteDiscountRequest.objects.filter(pk=request_id).values("privilege_id", "sponsor_id").first()
    if not reference:
        raise EconomyError("Unknown request")
    # Same lock order as physical QR: rollout / partner access / privilege / sponsor / offer.
    rollout = None
    if action == "accept":
        rollout = qr.require_gate(lock=True)
        _access(reference["sponsor_id"])
    else:
        # Serialize with delegation changes, even when credentials were revoked.
        SponsorAccess.objects.select_for_update().filter(sponsor_id=reference["sponsor_id"]).first()
    privilege = DiscountPass.objects.select_for_update().get(pk=reference["privilege_id"])
    request = RemoteDiscountRequest.objects.select_for_update().get(pk=request_id)
    sponsor = Sponsor.objects.select_for_update().get(pk=request.sponsor_id)
    if action == "cancel":
        authorized = actor_id == privilege.player_id
    else:
        authorized = (actor_id == request.invitation.recipient_id and actor_id != privilege.player_id
                      and actor_id == sponsor.messaging_representative_id)
    if not authorized:
        raise EconomyError("Not authorized for this request")
    target = {"accept": S.ACCEPTED, "decline": S.DECLINED, "cancel": S.CANCELLED}[action]
    if request.status == target:
        return request
    now = timezone.now()
    if request.status != S.PENDING or request.expires_at <= now:
        raise EconomyError("Request is no longer pending")
    if action == "accept":
        discount_rollout.require_access(rollout, player_id=privilege.player_id, sponsor_id=sponsor.pk)
        offer = MarketOffer.objects.select_for_update().filter(pk=request.offer_id, sponsor=sponsor).first()
        price = _check_offer(offer, privilege, sponsor, now)
        if price != request.final_price:
            raise EconomyError("Discount price changed; decline and send a new request")
        # No printable/usable QR is exposed. Use the same redemption record and stock path.
        redemption = DiscountQR.objects.create(privilege=privilege, issued_at=now,
            expires_at=min(privilege.expires_at, now + timedelta(seconds=qr.QR_SECONDS)))
        request.redemption = qr.commit_redemption(redemption, sponsor=sponsor, offer=offer, now=now)
    request.status = target
    request.resolved_at = now
    request.save(update_fields=["status", "resolved_at", "redemption"])
    peer_id = request.invitation.recipient_id if action == "cancel" else privilege.player_id
    notice = Invitation.objects.create(sender_id=actor_id, recipient_id=peer_id,
        invite_type=Invitation.INVITE_TYPE_MESSAGE,
        message=f"Coupon reservation {target}: {request.offer.title}"[:200])
    transaction.on_commit(lambda: _notify(notice))
    return request
