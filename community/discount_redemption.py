"""General privilege redemption. No ledger, order, stock or payment mutations."""
import uuid
from datetime import timedelta

from django.core import signing
from django.db import transaction
from django.utils import timezone

from .discount_services import discount_offers, redeemable_discount_offers, remaining_total
from . import discount_rollout
from .models import DiscountPass, DiscountQR, Sponsor, RemoteDiscountRequest
from .partner_access import require_partner_access
from .services import EconomyError, require_enabled
from .market_services import require_manager
from .inventory_services import check_discount_product, move_offer_stock
from .task_services import require_pilot

PREFIX = "PFC-DISCOUNT:"
QR_SECONDS = 300
CONFIRM_SALT = "pfc.discount-confirm.v1"
INTERNAL_CONFIRM_SALT = "pfc.discount-internal-confirm.v1"


def require_gate(*, lock=False, player_id=None, sponsor_id=None):
    require_enabled()
    rollout = discount_rollout.state(lock=lock)
    discount_rollout.require_access(rollout, player_id=player_id, sponsor_id=sponsor_id)
    return rollout


def remaining(privilege, sponsor_id=None, *, internal=False):
    uses = privilege.qr_tokens.filter(redeemed_at__isnull=False)
    total = remaining_total(privilege, uses.count()) if privilege.max_uses is not None else None
    partner = None
    if (internal or sponsor_id is not None) and privilege.max_uses_per_partner is not None:
        provider_uses = uses.filter(internal_actor__isnull=False) if internal else uses.filter(sponsor_id=sponsor_id)
        partner = max(0, privilege.max_uses_per_partner - provider_uses.count())
    return total, partner


def token_for(qr):
    return PREFIX + str(qr.pk)


def decode(token):
    if not isinstance(token, str) or len(token) != len(PREFIX) + 36 or not token.startswith(PREFIX):
        raise EconomyError("Invalid privilege QR")
    try:
        return uuid.UUID(token[len(PREFIX):])
    except ValueError as exc:
        raise EconomyError("Invalid privilege QR") from exc


def pending_remote(privilege, now):
    return privilege.remote_requests.filter(status="pending", expires_at__gt=now).exists()


def require_no_remote(privilege, now):
    if pending_remote(privilege, now):
        raise EconomyError("A reservation request is pending; cancel it or wait for its response")


@transaction.atomic
def issue_qr(*, player_id, pass_id, offer_id=None):
    rollout = require_gate(lock=True, player_id=player_id)
    require_pilot(player_id)
    privilege = DiscountPass.objects.select_for_update().filter(pk=pass_id).first()
    if not privilege:
        raise EconomyError("No valid privilege")
    business_actor_id = None
    if privilege.business_id:
        business = Sponsor.objects.select_for_update().filter(pk=privilege.business_id,
            is_active=True, corporate_discount_enabled=True, messaging_representative_id=player_id).first()
        if not business:
            raise EconomyError("No valid privilege")
        require_gate(player_id=player_id, sponsor_id=business.pk)
        business_actor_id = player_id
    elif privilege.player_id != player_id:
        raise EconomyError("No valid privilege")
    now = timezone.now()
    if not privilege or not privilege.issued_at <= now < privilege.expires_at:
        raise EconomyError("No valid privilege")
    require_no_remote(privilege, now)
    if remaining(privilege)[0] == 0:
        raise EconomyError("No remaining uses")
    selected = None
    if offer_id is not None:
        try:
            offer_id = uuid.UUID(str(offer_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise EconomyError("Invalid discount offer") from exc
        selected = redeemable_discount_offers(now, rollout=rollout).filter(
            pk=offer_id, reservation_required=False,
            **{f"{privilege.tier}_price__isnull": False}).first()
        if selected is None or (privilege.business_id and
                (selected.sponsor_id is None or selected.sponsor_id == privilege.business_id)):
            raise EconomyError("This offer is unavailable for this privilege")
        discount_rollout.require_access(rollout, player_id=player_id,
            sponsor_id=selected.sponsor_id, internal=selected.sponsor_id is None)
        if remaining(privilege, selected.sponsor_id, internal=selected.sponsor_id is None)[1] == 0:
            raise EconomyError("No remaining uses at this partner")
    # Supersede any previous unredeemed QR. No usage is charged.
    privilege.qr_tokens.filter(invalidated_at__isnull=True, redeemed_at__isnull=True).update(invalidated_at=now)
    return DiscountQR.objects.create(privilege=privilege, issued_at=now, business_actor_id=business_actor_id,
        selected_offer=selected, selected_sponsor_id=selected.sponsor_id if selected else None,
        selected_price=getattr(selected, f"{privilege.tier}_price") if selected else None,
        expires_at=min(privilege.expires_at, now + timedelta(seconds=QR_SECONDS)))


def _check(qr, privilege, sponsor, now, *, rollout, lock=False):
    if (not qr or qr.invalidated_at is not None or qr.redeemed_at is not None or
            not qr.issued_at <= now < qr.expires_at or
            not privilege.issued_at <= now < privilege.expires_at):
        raise EconomyError("Invalid, expired or already used privilege QR")
    require_no_remote(privilege, now)
    if privilege.business_id:
        # Corporate pilot is external QR only; no self-redemption or use by a revoked representative.
        if sponsor is None or sponsor.pk == privilege.business_id or not qr.business_actor_id:
            raise EconomyError("Corporate privilege unavailable at this provider")
        businesses = Sponsor.objects.select_for_update() if lock else Sponsor.objects
        if not businesses.filter(pk=privilege.business_id, is_active=True, corporate_discount_enabled=True,
                messaging_representative_id=qr.business_actor_id).first():
            raise EconomyError("Corporate representative is no longer authorized")
        if lock and not DiscountQR.objects.filter(pk=qr.pk, invalidated_at__isnull=True, redeemed_at__isnull=True).exists():
            raise EconomyError("Invalidated corporate privilege QR")
        discount_rollout.require_access(rollout, player_id=qr.business_actor_id, sponsor_id=privilege.business_id)
        require_pilot(qr.business_actor_id)
    else:
        require_pilot(privilege.player_id)
    sponsor_id = sponsor.pk if sponsor is not None else None
    if (sponsor is not None and not sponsor.is_active) or not discount_offers(now).filter(
            sponsor_id=sponsor_id, reservation_required=False, **{f"{privilege.tier}_price__isnull": False}).exists():
        raise EconomyError("This provider has no current offers for this privilege")
    total, partner = remaining(privilege, sponsor_id, internal=sponsor is None)
    if total == 0 or partner == 0:
        raise EconomyError("No remaining uses at this partner")
    return total, partner


def _redemption_offer(qr, sponsor_id, offer_id, *, lock=False):
    """Bound QRs cannot be reassigned, even by a modified scanner request."""
    if qr.selected_offer_id is None:
        # Legacy unbound tokens and the inventory-only service API.
        return check_discount_product(offer_id, sponsor_id, qr.privilege.tier, lock=lock)
    if qr.selected_sponsor_id != sponsor_id:
        raise EconomyError("The player selected a different provider")
    if offer_id and str(offer_id) != str(qr.selected_offer_id):
        raise EconomyError("The player selected a different offer")
    qs = discount_offers().select_related(None)
    if lock:
        qs = qs.select_for_update(of=("self",))
    offer = qs.filter(pk=qr.selected_offer_id, sponsor_id=sponsor_id,
        reservation_required=False, **{f"{qr.privilege.tier}_price__isnull": False}).first()
    if offer is None or getattr(offer, f"{qr.privilege.tier}_price") != qr.selected_price:
        raise EconomyError("The selected offer or price changed; generate a new QR")
    if offer.inventory_item_id:
        check_discount_product(offer.pk, sponsor_id, qr.privilege.tier, lock=lock)
    return offer


def preview(*, access_id, version, token, offer_id=None):
    rollout = require_gate()
    access = require_partner_access(access_id, version)
    discount_rollout.require_access(rollout, sponsor_id=access.sponsor_id)
    qr = DiscountQR.objects.select_related("privilege__player").filter(pk=decode(token)).first()
    if not qr:
        raise EconomyError("Invalid privilege QR")
    discount_rollout.require_access(rollout, player_id=qr.privilege.player_id, sponsor_id=access.sponsor_id)
    total, partner = _check(qr, qr.privilege, access.sponsor, timezone.now(), rollout=rollout)
    # Confirmation is scoped to the authorized partner and its current credential version.
    offer = _redemption_offer(qr, access.sponsor_id, offer_id)
    confirmation = signing.dumps({"qr": str(qr.pk), "access": access.pk, "version": version,
                                 "offer": str(offer.pk) if offer else None},
                                 salt=CONFIRM_SALT)
    return qr, total, partner, confirmation


@transaction.atomic
def redeem(*, access_id, version, confirmation):
    rollout = require_gate(lock=True)
    access = require_partner_access(access_id, version, lock=True)
    discount_rollout.require_access(rollout, sponsor_id=access.sponsor_id)
    if not isinstance(confirmation, str) or len(confirmation) > 1024:
        raise EconomyError("Invalid confirmation")
    try:
        data = signing.loads(confirmation, salt=CONFIRM_SALT, max_age=QR_SECONDS)
        if data["access"] != access.pk or data["version"] != version:
            raise ValueError
        qr_id = uuid.UUID(data["qr"])
    except (signing.BadSignature, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise EconomyError("Invalid or expired confirmation") from exc
    # Serialize every issue/redeem for a privilege, including across partners.
    reference = DiscountQR.objects.filter(pk=qr_id).values_list("privilege_id", flat=True).first()
    if not reference:
        raise EconomyError("Invalid privilege QR")
    privilege = DiscountPass.objects.select_for_update().get(pk=reference)
    discount_rollout.require_access(rollout, player_id=privilege.player_id, sponsor_id=access.sponsor_id)
    qr = DiscountQR.objects.filter(pk=qr_id, privilege=privilege).first()
    sponsor = Sponsor.objects.select_for_update().get(pk=access.sponsor_id)
    now = timezone.now()
    _check(qr, privilege, sponsor, now, rollout=rollout, lock=True)
    if qr.selected_offer_id and data.get("offer") != str(qr.selected_offer_id):
        raise EconomyError("Invalid selected offer confirmation")
    offer = _redemption_offer(qr, sponsor.pk, data.get("offer"), lock=True)
    return commit_redemption(qr, sponsor=sponsor, offer=offer, now=now)


def commit_redemption(qr, *, sponsor, offer, now, internal_actor_id=None):
    """Common usage record; caller holds privilege and relevant provider/offer locks."""
    if offer and offer.inventory_item_id:
        move_offer_stock(offer, -1, reason="discount", reference=qr.pk)
    qr.sponsor = sponsor
    qr.internal_actor_id = internal_actor_id
    qr.redeemed_at = now
    qr.save(update_fields=["sponsor", "internal_actor", "redeemed_at"])
    return qr


def _require_internal_manager(actor_id):
    require_enabled()
    require_pilot(actor_id)
    require_manager(actor_id)


def preview_internal(*, actor_id, token, offer_id=None):
    _require_internal_manager(actor_id)
    rollout = require_gate()
    qr = DiscountQR.objects.select_related("privilege__player").filter(pk=decode(token)).first()
    if not qr:
        raise EconomyError("Invalid privilege QR")
    discount_rollout.require_access(rollout, player_id=qr.privilege.player_id, internal=True)
    total, partner = _check(qr, qr.privilege, None, timezone.now(), rollout=rollout)
    offer = _redemption_offer(qr, None, offer_id)
    confirmation = signing.dumps({"qr": str(qr.pk), "actor": actor_id, "revision": rollout.revision,
                                 "offer": str(offer.pk) if offer else None},
                                 salt=INTERNAL_CONFIRM_SALT)
    return qr, total, partner, confirmation


@transaction.atomic
def redeem_internal(*, actor_id, confirmation):
    _require_internal_manager(actor_id)
    rollout = require_gate(lock=True)
    discount_rollout.require_access(rollout, internal=True)
    if not isinstance(confirmation, str) or len(confirmation) > 1024:
        raise EconomyError("Invalid confirmation")
    try:
        data = signing.loads(confirmation, salt=INTERNAL_CONFIRM_SALT, max_age=QR_SECONDS)
        if data["actor"] != actor_id or data["revision"] != rollout.revision:
            raise ValueError
        qr_id = uuid.UUID(data["qr"])
    except (signing.BadSignature, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise EconomyError("Invalid or expired confirmation") from exc
    reference = DiscountQR.objects.filter(pk=qr_id).values_list("privilege_id", flat=True).first()
    if not reference:
        raise EconomyError("Invalid privilege QR")
    privilege = DiscountPass.objects.select_for_update().get(pk=reference)
    discount_rollout.require_access(rollout, player_id=privilege.player_id, internal=True)
    qr = DiscountQR.objects.filter(pk=qr_id, privilege=privilege).first()
    now = timezone.now()
    _check(qr, privilege, None, now, rollout=rollout, lock=True)
    if qr.selected_offer_id and data.get("offer") != str(qr.selected_offer_id):
        raise EconomyError("Invalid selected offer confirmation")
    offer = _redemption_offer(qr, None, data.get("offer"), lock=True)
    return commit_redemption(qr, sponsor=None, offer=offer, now=now, internal_actor_id=actor_id)
