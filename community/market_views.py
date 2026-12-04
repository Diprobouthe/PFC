"""Mobile-friendly Market. No cash, checkout provider or conversion rates."""
import uuid
from datetime import datetime, time
from decimal import Decimal
from io import BytesIO

from django import forms
from django.contrib import messages
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST, require_GET
from PIL import Image, ImageOps

from .integration import pilot_config, private_wallet_summary
from .market_services import (is_manager, require_manager, purchase, close_order,
                              burn_credits, treasury_summary)
from .models import MarketOffer, MarketOrder, Wallet, TreasuryBurn, LedgerEntry, LedgerTransaction
from .services import EconomyError, UNITS_PER_CREDIT
from .task_views import _pilot_player


def credits(units):
    return Decimal(units) / UNITS_PER_CREDIT


def _manager(request):
    player = _pilot_player(request)
    if not is_manager(player.pk):
        raise Http404
    return player


def _balance(player):
    amount = Wallet.objects.filter(player=player).values_list("balance_units", flat=True).first()
    return credits(amount) if amount is not None else None


class StyledForm(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if field.widget.is_hidden:
                continue
            field.widget.attrs["class"] = ("form-select" if isinstance(field.widget, forms.Select)
                else "form-check-input" if isinstance(field.widget, forms.CheckboxInput)
                else "form-control")


class OfferForm(StyledForm):
    revision = forms.CharField(required=False, widget=forms.HiddenInput)
    old_quantity = forms.IntegerField(required=False, widget=forms.HiddenInput)
    title = forms.CharField(max_length=100)
    category = forms.ChoiceField(choices=MarketOffer.Category.choices)
    description = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 4}))
    price = forms.DecimalField(label="Price (CB)", min_value=Decimal("0.001"),
                               max_digits=12, decimal_places=3)
    quantity = forms.IntegerField(label="Available quantity", min_value=0, max_value=100000)
    expiry = forms.DateField(required=False, label="Last available day",
                            widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    image = forms.ImageField(required=False, label="Optional photo")
    remove_image = forms.BooleanField(required=False)
    is_active = forms.BooleanField(required=False, initial=True, label="Published")

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if not image:
            return None
        if image.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Photo must be at most 5 MB.")
        try:
            image.seek(0)
            with Image.open(image) as original:
                if original.format not in {"JPEG", "PNG", "WEBP"}:
                    raise forms.ValidationError("Use a JPEG, PNG or WebP photo.")
                if original.width * original.height > 20000000:
                    raise forms.ValidationError("Photo is too large.")
                safe = ImageOps.exif_transpose(original).convert("RGB")
                safe.thumbnail((1200, 1200))
                output = BytesIO()
                safe.save(output, format="JPEG", quality=85, optimize=True)
            return ContentFile(output.getvalue(), name="offer.jpg")
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise forms.ValidationError("Invalid photo.") from exc


class BuyForm(forms.Form):
    order_id = forms.UUIDField()
    revision = forms.DateTimeField()


class BurnForm(StyledForm):
    burn_id = forms.UUIDField(widget=forms.HiddenInput)
    amount = forms.DecimalField(label="CB to retire", min_value=Decimal("0.001"),
                                max_digits=12, decimal_places=3)
    reason = forms.CharField(max_length=200)
    confirm = forms.BooleanField(label="I understand that these Chinese Boules will be permanently retired.")


def offer_rows(qs):
    """Render plain values, not ORM instances or image FieldFile objects."""
    storage = MarketOffer._meta.get_field("image").storage
    categories = dict(MarketOffer.Category.choices)
    rows = qs.values("pk", "title", "description", "category", "price_units",
                     "available_quantity", "image", "is_active", "expires_at", "updated_at")
    return [
        {"offer": {"pk": r["pk"], "title": r["title"], "description": r["description"],
                   "get_category_display": categories.get(r["category"], r["category"]),
                   "available_quantity": r["available_quantity"],
                   "image": {"url": storage.url(r["image"])} if r["image"] else None,
                   "is_active": r["is_active"], "expires_at": r["expires_at"]},
         "price": credits(r["price_units"]), "revision": r["updated_at"].isoformat(),
         "order_id": uuid.uuid4()} for r in rows.iterator(chunk_size=200)
    ]


def order_rows(qs):
    statuses = dict(MarketOrder.Status.choices)
    rows = qs.values("pk", "title_snapshot", "description_snapshot", "price_units",
                     "status", "created_at", "closed_at", "close_reason",
                     "buyer__name", "closed_by__name")
    return [
        {"order": {"pk": r["pk"], "title_snapshot": r["title_snapshot"],
                   "description_snapshot": r["description_snapshot"],
                   "get_status_display": statuses.get(r["status"], r["status"]),
                   "created_at": r["created_at"], "closed_at": r["closed_at"],
                   "close_reason": r["close_reason"],
                   "buyer": {"name": r["buyer__name"]},
                   "closed_by": {"name": r["closed_by__name"] or ""}},
         "price": credits(r["price_units"])} for r in rows.iterator(chunk_size=200)
    ]


@require_GET
def wallet(request):
    player = _pilot_player(request)
    summary = private_wallet_summary(player.pk)
    if summary is None:
        raise Http404
    entries = LedgerEntry.objects.filter(wallet__player=player).order_by(
        "-transaction__created_at", "-pk").values(
        "delta_units", "transaction__kind", "transaction__created_at")[:30]
    kinds = dict(LedgerTransaction.Kind.choices)
    history = [{"entry": {"transaction": {
                    "get_kind_display": kinds.get(r["transaction__kind"], r["transaction__kind"]),
                    "created_at": r["transaction__created_at"]}},
                "amount": credits(r["delta_units"])} for r in entries]
    return render(request, "community/wallet.html", {
        "player": player, "community_wallet": summary, "history": history,
    })


@require_GET
def market(request):
    player = _pilot_player(request)
    now = timezone.now()
    offers = MarketOffer.objects.filter(is_active=True, available_quantity__gt=0).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now))
    category = request.GET.get("category", "")
    if category in MarketOffer.Category.values:
        offers = offers.filter(category=category)
    balance = _balance(player)
    return render(request, "community/market.html", {
        "rows": offer_rows(offers), "balance": balance, "manager": is_manager(player.pk),
        "categories": MarketOffer.Category.choices, "category": category,
    })


@csrf_protect
@require_POST
def buy(request, offer_id):
    player = _pilot_player(request)
    form = BuyForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Invalid purchase. Please review the offer again.")
        return redirect("community:market")
    try:
        purchase(buyer_id=player.pk, offer_id=offer_id, **form.cleaned_data)
        messages.success(request, "Purchase recorded. The community will arrange delivery.")
        return redirect("community:market_orders")
    except EconomyError as exc:
        messages.error(request, str(exc))
        return redirect("community:market")


@require_GET
def orders(request):
    player = _pilot_player(request)
    return render(request, "community/market_orders.html", {
        "rows": order_rows(MarketOrder.objects.filter(buyer=player)),
        "balance": _balance(player),
    })


@require_GET
def manage(request):
    _manager(request)
    totals = {key: credits(value) for key, value in treasury_summary().items()}
    burns = [{"burn": {"reason": row["reason"], "actor": {"name": row["actor__name"]},
                       "created_at": row["created_at"]}, "amount": credits(row["units"])}
             for row in TreasuryBurn.objects.order_by("-created_at").values(
                 "reason", "actor__name", "created_at", "units")[:20]]
    return render(request, "community/market_manage.html", {
        "offers": offer_rows(MarketOffer.objects.all()),
        "pending": order_rows(MarketOrder.objects.filter(status=MarketOrder.Status.PENDING).select_related("buyer")),
        "closed": order_rows(MarketOrder.objects.exclude(status=MarketOrder.Status.PENDING)
                             .select_related("buyer", "closed_by")[:100]),
        "totals": totals, "burns": burns, "burn_form": BurnForm(initial={"burn_id": uuid.uuid4()}),
    })


@csrf_protect
@require_http_methods(["GET", "POST"])
def offer_editor(request, offer_id=None):
    player = _manager(request)
    offer = get_object_or_404(MarketOffer, pk=offer_id) if offer_id else None
    zone = pilot_config()[2]
    initial = {}
    if offer:
        initial = {"title": offer.title, "category": offer.category, "description": offer.description,
                   "price": credits(offer.price_units), "quantity": offer.available_quantity,
                   "is_active": offer.is_active, "revision": offer.updated_at.isoformat(),
                   "old_quantity": offer.available_quantity,
                   "expiry": offer.expires_at.astimezone(zone).date() if offer.expires_at else None}
    form = OfferForm(request.POST if request.method == "POST" else None, request.FILES or None,
                     initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                require_manager(player.pk)
                if offer_id:
                    offer = MarketOffer.objects.select_for_update().get(pk=offer_id)
                    if (parse_datetime(data["revision"]) != offer.updated_at or
                            data["old_quantity"] != offer.available_quantity):
                        raise EconomyError("Offer or stock changed. Reload before editing.")
                else:
                    offer = MarketOffer(created_by=player)
                offer.title = data["title"]
                offer.description = data["description"]
                offer.category = data["category"]
                offer.price_units = int(data["price"] * UNITS_PER_CREDIT)
                offer.available_quantity = data["quantity"]
                offer.is_active = data["is_active"]
                offer.expires_at = datetime.combine(data["expiry"], time.max, tzinfo=zone) if data["expiry"] else None
                offer.updated_by = player
                if data["image"]:
                    offer.image = data["image"]
                elif data["remove_image"]:
                    offer.image = ""
                offer.save()
            messages.success(request, "Offer saved.")
            return redirect("community:market_manage")
        except (EconomyError, ValueError) as exc:
            form.add_error(None, str(exc))
    return render(request, "community/market_offer_editor.html", {"offer": offer, "form": form})


@csrf_protect
@require_POST
def order_action(request, order_id):
    player = _manager(request)
    try:
        close_order(actor_id=player.pk, order_id=order_id, action=request.POST.get("action"),
                    reason=request.POST.get("reason", ""))
        messages.success(request, "Order updated.")
    except EconomyError as exc:
        messages.error(request, str(exc))
    return redirect("community:market_manage")


@csrf_protect
@require_POST
def burn(request):
    player = _manager(request)
    form = BurnForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid amount, reason and confirmation.")
    else:
        try:
            data = form.cleaned_data
            burn_credits(actor_id=player.pk, burn_id=data["burn_id"],
                         units=int(data["amount"] * UNITS_PER_CREDIT), reason=data["reason"])
            messages.success(request, "Chinese Boules permanently retired.")
        except EconomyError as exc:
            messages.error(request, str(exc))
    return redirect("community:market_manage")
