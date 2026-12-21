"""Available inventory and Market allocation share one transactional stock path.

Lock order: existing offer -> inventory item. No inventory path acquires the
issuer lock. Offer attachment is permanent, and manual edits recheck attachment
after locking the item to handle a concurrent first attachment.
"""
import uuid

from django.db import transaction
from django.utils import timezone
from .models import InventoryItem, InventoryMovement, MarketOffer
from .services import EconomyError

MAX_QUANTITY = 2147483647


def _validate_quantity(quantity):
    if type(quantity) is not int or not 0 <= quantity <= MAX_QUANTITY:
        raise EconomyError("Invalid inventory quantity")


def _movement(item, delta, reason, reference="", *, actor_id=None, access_id=None, event_id=None):
    return InventoryMovement.objects.create(id=event_id or uuid.uuid4(), item=item, delta=delta,
        balance=item.quantity, reason=reason, reference=str(reference),
        actor_id=actor_id, sponsor_access_id=access_id)


def _locked_item(item_id, sponsor_id):
    item = InventoryItem.objects.select_for_update().defer("image").filter(pk=item_id, sponsor_id=sponsor_id).first()
    if not item:
        raise EconomyError("Inventory item not found")
    return item


def _lock_pair(item_id, sponsor_id):
    offer = MarketOffer.objects.select_for_update().filter(inventory_item_id=item_id, sponsor_id=sponsor_id).first()
    item = _locked_item(item_id, sponsor_id)
    current = MarketOffer.objects.filter(inventory_item_id=item.pk).values_list("pk", flat=True).first()
    if current != (offer.pk if offer else None):
        raise EconomyError("Inventory changed. Reload and retry.")
    if offer and offer.sponsor_id != sponsor_id:
        raise EconomyError("Inventory provider mismatch")
    return item, offer


@transaction.atomic
def create_item(*, sponsor_id, name, variant, quantity, image=None, actor_id=None, access_id=None,
                event_id=None):
    _validate_quantity(quantity)
    if not name.strip() or len(name.strip()) > 100 or len(variant.strip()) > 100:
        raise EconomyError("Inventory name is required")
    # Use the request identifier as the item ID for safe retries.
    item_id = event_id or uuid.uuid4()
    item, created = InventoryItem.objects.get_or_create(pk=item_id, defaults={
        "sponsor_id": sponsor_id, "name": name.strip(), "variant": variant.strip(),
        "quantity": quantity, "image": image or None})
    if not created:
        if item.sponsor_id != sponsor_id or item.name != name.strip() or item.variant != variant.strip():
            raise EconomyError("Inventory reference already used")
        return item
    _movement(item, quantity, "initial", actor_id=actor_id, access_id=access_id)
    return item


@transaction.atomic
def edit_item(*, sponsor_id, item_id, name, variant, image=None, remove_image=False):
    item = _locked_item(item_id, sponsor_id)
    if not name.strip():
        raise EconomyError("Inventory name is required")
    item.name, item.variant = name.strip(), variant.strip()
    if image:
        item.image = image
    elif remove_image:
        item.image = None
    fields = ["name", "variant"]
    if image or remove_image:
        fields.append("image")
    item.save(update_fields=fields)
    return item


@transaction.atomic
def adjust(*, sponsor_id, item_id, event_id, delta=None, quantity=None, expected=None,
           actor_id=None, access_id=None):
    item, offer = _lock_pair(item_id, sponsor_id)
    prior = InventoryMovement.objects.filter(pk=event_id).first()
    if prior:
        if prior.item_id != item.pk or prior.reason != "manual":
            raise EconomyError("Inventory reference already used")
        return item
    if (delta is None) == (quantity is None):
        raise EconomyError("Invalid inventory quantity")
    if delta is not None and type(delta) is not int:
        raise EconomyError("Invalid inventory quantity")
    if quantity is not None and expected != item.quantity:
        raise EconomyError("Inventory changed. Reload and retry.")
    target = item.quantity + delta if delta is not None else quantity
    _validate_quantity(target)
    change = target - item.quantity
    item.quantity = target
    item.save(update_fields=["quantity"])
    # Off-market sales normally leave the allocation alone. Never oversell.
    if offer and offer.available_quantity > target:
        offer.available_quantity = target
        offer.save(update_fields=["available_quantity"])
    _movement(item, change, "manual", actor_id=actor_id, access_id=access_id, event_id=event_id)
    return item


@transaction.atomic
def link_offer(*, sponsor_id, item_id, offer_id):
    offer = MarketOffer.objects.select_for_update().filter(pk=offer_id, sponsor_id=sponsor_id,
                                                           category=MarketOffer.Category.PRODUCT).first()
    if not offer:
        raise EconomyError("Offer not found")
    item = _locked_item(item_id, sponsor_id)
    if offer.inventory_item_id == item.pk:
        return offer
    if offer.inventory_item_id or MarketOffer.objects.filter(inventory_item_id=item.pk).exists():
        raise EconomyError("Inventory item or offer is already linked")
    if offer.available_quantity > item.quantity:
        raise EconomyError("Market quantity exceeds available inventory")
    offer.inventory_item = item
    # Invalidate stale edit forms when attaching, but do not change quantity.
    offer.save(update_fields=["inventory_item", "updated_at"])
    return offer


@transaction.atomic
def allocate(*, sponsor_id, item_id, quantity, expected):
    _validate_quantity(quantity)
    item, offer = _lock_pair(item_id, sponsor_id)
    if not offer:
        raise EconomyError("Offer not found")
    if expected != offer.available_quantity:
        raise EconomyError("Inventory changed. Reload and retry.")
    if quantity > item.quantity:
        raise EconomyError("Market quantity exceeds available inventory")
    offer.available_quantity = quantity
    offer.save(update_fields=["available_quantity"])
    return offer


def validate_allocation(offer, sponsor_id, quantity, category=None):
    """Call while existing offer is locked by the Market editor."""
    if offer.inventory_item_id:
        if category != MarketOffer.Category.PRODUCT:
            raise EconomyError("A linked inventory offer must remain a product")
        item = _locked_item(offer.inventory_item_id, sponsor_id)
        if quantity > item.quantity:
            raise EconomyError("Market quantity exceeds available inventory")


def move_offer_stock(offer, delta, *, reason, reference):
    """Caller owns offer lock and transaction; updates both quantities exactly once."""
    target = offer.available_quantity + delta
    _validate_quantity(target)
    if offer.inventory_item_id:
        item = _locked_item(offer.inventory_item_id, offer.sponsor_id)
        total = item.quantity + delta
        _validate_quantity(total)
        if target > total:
            raise EconomyError("Market quantity exceeds available inventory")
        item.quantity = total
        item.save(update_fields=["quantity"])
        _movement(item, delta, reason, reference)
    offer.available_quantity = target
    offer.save(update_fields=["available_quantity"])


def discount_product_offers(sponsor_id):
    from .discount_services import discount_offers
    return discount_offers().filter(sponsor_id=sponsor_id, reservation_required=False, category=MarketOffer.Category.PRODUCT,
                                    inventory_item__isnull=False)


def check_discount_product(offer_id, sponsor_id, tier, *, lock=False):
    if not offer_id:
        return None
    try:
        offer_id = uuid.UUID(str(offer_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise EconomyError("Invalid inventory product") from exc
    # Lock only the offer, never nullable outer-joined relations.
    qs = MarketOffer.objects
    if lock:
        qs = qs.select_for_update()
    offer = qs.filter(pk=offer_id, sponsor_id=sponsor_id, reservation_required=False, category=MarketOffer.Category.PRODUCT,
                      inventory_item__isnull=False).first()
    now = timezone.now()
    if (not offer or not offer.is_active or not offer.available_quantity or offer.euro_price is None
            or getattr(offer, f"{tier}_price") is None
            or (offer.expires_at and offer.expires_at <= now)):
        raise EconomyError("Inventory product is unavailable for this privilege")
    return offer
