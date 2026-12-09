"""Short-lived Market collection proof; never a player login or payment token."""
import uuid

from django.core import signing

from .models import MarketOrder
from .market_services import (close_order, require_delivery_permission,
                              require_delivery_buyer, require_delivery_order)
from .services import EconomyError

QR_SALT = "pfc.market-redemption.v1"
QR_PREFIX = "PFC-REDEEM:"
QR_MAX_AGE_SECONDS = 300


def issue_collection_token(order):
    if order.status != MarketOrder.Status.PENDING:
        raise EconomyError("Order is no longer awaiting delivery")
    return QR_PREFIX + signing.dumps(
        {"order": str(order.pk), "buyer": order.buyer_id}, salt=QR_SALT
    )


def decode_collection_token(token):
    if not isinstance(token, str) or len(token) > 1024 or not token.startswith(QR_PREFIX):
        raise EconomyError("Invalid collection QR")
    try:
        payload = signing.loads(token[len(QR_PREFIX):], salt=QR_SALT,
                                max_age=QR_MAX_AGE_SECONDS)
        order_id = uuid.UUID(payload["order"])
        buyer_id = payload["buyer"]
        if type(buyer_id) is not int or buyer_id <= 0:
            raise ValueError
        return order_id, buyer_id
    except signing.SignatureExpired as exc:
        raise EconomyError("Collection QR expired; ask the buyer to refresh it") from exc
    except (signing.BadSignature, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise EconomyError("Invalid collection QR") from exc


def preview_collection(*, actor_id, token):
    require_delivery_permission(actor_id)
    order_id, buyer_id = decode_collection_token(token)
    require_delivery_buyer(actor_id, buyer_id)
    order = MarketOrder.objects.select_related("buyer").filter(
        pk=order_id, buyer_id=buyer_id, status=MarketOrder.Status.PENDING
    ).first()
    if not order:
        raise EconomyError("Order is not awaiting delivery")
    require_delivery_order(actor_id, order)
    return order


def redeem_collection(*, actor_id, token):
    require_delivery_permission(actor_id)
    order_id, buyer_id = decode_collection_token(token)
    require_delivery_buyer(actor_id, buyer_id)
    # close_order checks the owner and pending status under its row lock.
    # No extra ledger entry: payment was already made at purchase.
    return close_order(actor_id=actor_id, order_id=order_id, action="deliver",
                       reason="QR verified", expected_buyer_id=buyer_id)


def preview_partner_collection(*, access_id, version, token):
    from .partner_access import require_partner_access
    access = require_partner_access(access_id, version)
    order_id, buyer_id = decode_collection_token(token)
    order = MarketOrder.objects.filter(pk=order_id, buyer_id=buyer_id,
        sponsor_id=access.sponsor_id, status=MarketOrder.Status.PENDING).first()
    if not order:
        raise EconomyError("This coupon is not awaiting delivery at your shop")
    return order


def redeem_partner_collection(*, access_id, version, token):
    order_id, buyer_id = decode_collection_token(token)
    return close_order(order_id=order_id, action="deliver", reason="Partner QR verified",
        expected_buyer_id=buyer_id, partner_access_id=access_id, partner_version=version)
