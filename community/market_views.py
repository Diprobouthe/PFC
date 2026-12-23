"""Mobile-friendly Market. No cash, checkout provider or conversion rates."""
import uuid
import json
from datetime import datetime, time
from decimal import Decimal

from django import forms
from django.utils.translation import gettext as _, gettext_lazy
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_GET

from pfc_core.media_uploads import normalize_market_photo
from pfc_core.directory import directory_context

from .inventory_services import validate_allocation
from .integration import pilot_config, private_wallet_summary
from .treasury_views import contribution_context
from .market_services import (is_manager, require_manager, purchase, close_order,
                              burn_credits, treasury_summary, can_confirm_delivery)
from .models import MarketOffer, MarketOrder, Wallet, TreasuryBurn, LedgerEntry, Sponsor, BusinessCategory
from .services import EconomyError, UNITS_PER_CREDIT
from .task_views import _pilot_player
from .market_redemption import (issue_collection_token, preview_collection,
                                redeem_collection, QR_MAX_AGE_SECONDS)


def credits(units):
    return Decimal(units) / UNITS_PER_CREDIT if units is not None else None


def _manager(request):
    player = _pilot_player(request)
    if not is_manager(player.pk):
        raise Http404
    return player


def _delivery_actor(request):
    player = _pilot_player(request)
    if not can_confirm_delivery(player.pk):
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
    sponsor = forms.ModelChoiceField(queryset=Sponsor.objects.none(), required=False,
                                     label=gettext_lazy("Sponsor (optional)"))
    title = forms.CharField(max_length=100, label=gettext_lazy("Title"))
    category = forms.ChoiceField(choices=MarketOffer.Category.choices, label=gettext_lazy("Offer category"))
    description = forms.CharField(label=gettext_lazy("Description"), max_length=2000, widget=forms.Textarea(attrs={"rows": 4}))
    cb_purchase_enabled = forms.ChoiceField(label=gettext_lazy("Available for direct CB purchase"), choices=[("yes", gettext_lazy("Yes")), ("no", gettext_lazy("No"))], required=False, initial="yes")
    price = forms.DecimalField(label=gettext_lazy("Price (CB)"), required=False, min_value=Decimal("0.001"),
                               max_digits=12, decimal_places=3)
    euro_price = forms.DecimalField(label=gettext_lazy("Regular price (€; blank = no euro offer)"), required=False, min_value=Decimal("0.01"), max_digits=10, decimal_places=2)
    bronze_price = forms.DecimalField(label=gettext_lazy("Bronze final price (€)"), required=False, min_value=Decimal("0.01"), max_digits=10, decimal_places=2)
    silver_price = forms.DecimalField(label=gettext_lazy("Silver final price (€)"), required=False, min_value=Decimal("0.01"), max_digits=10, decimal_places=2)
    gold_price = forms.DecimalField(label=gettext_lazy("Gold final price (€)"), required=False, min_value=Decimal("0.01"), max_digits=10, decimal_places=2)
    sponsor_credit = forms.DecimalField(label=gettext_lazy("Sponsor credit per delivered unit (CB)"),
        required=False, min_value=Decimal("0"), max_digits=12, decimal_places=3,
        help_text=gettext_lazy("Credited only on confirmed delivery, not purchase. Leave blank for zero. Changes apply to future purchases only."))
    reservation_required = forms.BooleanField(required=False, label=gettext_lazy("Reservation required — use Messaging"))
    collective_enabled = forms.BooleanField(required=False, label=gettext_lazy("Allow collective purchase (2–6 players)"))
    quantity = forms.IntegerField(label=gettext_lazy("Available quantity"), min_value=0, max_value=100000)
    expiry = forms.DateField(required=False, label=gettext_lazy("Last available day"),
                            widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    image = forms.ImageField(required=False, label=gettext_lazy("Optional photo"))
    remove_image = forms.BooleanField(required=False, label=gettext_lazy("Remove image"))
    is_active = forms.BooleanField(required=False, initial=True, label=gettext_lazy("Published"))

    def __init__(self, *args, offer=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.offer = offer
        qs = Sponsor.objects.filter(is_active=True)
        if offer and offer.sponsor_id:
            qs = Sponsor.objects.filter(Q(is_active=True) | Q(pk=offer.sponsor_id))
        self.fields["sponsor"].queryset = qs
        if offer and (offer.orders.exists() or offer.tournamentprizeplan_set.exists()):
            self.fields["sponsor"].disabled = True
            self.fields["sponsor"].help_text = _("Sponsor is fixed after the first purchase or prize reservation.")

    def clean(self):
        data = super().clean()
        # Existing callers without the new mode field retain their old mode and prices.
        mode = data.get("cb_purchase_enabled")
        enabled = mode == "yes" if mode else (self.offer.cb_purchase_enabled if self.offer else True)
        data["cb_purchase_enabled"] = enabled
        if enabled and data.get("price") is None:
            self.add_error("price", _("A positive CB price is required for CB purchases."))
        for field in ("euro_price", "bronze_price", "silver_price", "gold_price"):
            if field not in self.data and self.offer:
                data[field] = getattr(self.offer, field)
        regular = data.get("euro_price")
        tiers = [(field, data.get(field)) for field in ("bronze_price", "silver_price", "gold_price")]
        previous = regular
        for field, value in tiers:
            if value is None:
                continue
            if regular is None or value >= regular:
                self.add_error(field, _("Discount price must be positive and below the regular euro price."))
            elif previous is not None and value > previous:
                self.add_error(field, _("Higher tiers cannot cost more than lower tiers."))
            previous = value
        if data.get("is_active") and not enabled and regular is None:
            self.add_error("euro_price", _("A published offer requires at least one purchase mode."))
        if data.get("reservation_required") and (not data.get("sponsor") or not any(v is not None for _, v in tiers)):
            self.add_error("reservation_required", _("Choose a business and at least one discount price."))
        if data.get("sponsor_credit") and not data.get("sponsor"):
            self.add_error("sponsor_credit", _("Choose a Sponsor before setting a credit."))
        return data

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if not image:
            return None
        return normalize_market_photo(image, filename="offer.jpg")


class BusinessCategoriesForm(forms.Form):
    def clean_categories(self):
        categories = self.cleaned_data['categories']
        from .evidence_review_views import enabled
        if enabled() and len(categories) != 1:
            raise forms.ValidationError(_('Select exactly one business category.'))
        return categories

    categories = forms.ModelMultipleChoiceField(
        queryset=BusinessCategory.objects.filter(key__in=BusinessCategory.Key.values),
        required=False,
        label=gettext_lazy("Business categories"),
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )


class BuyForm(forms.Form):
    order_id = forms.UUIDField()
    revision = forms.DateTimeField()


class BurnForm(StyledForm):
    burn_id = forms.UUIDField(widget=forms.HiddenInput)
    amount = forms.DecimalField(label=gettext_lazy("CB to retire"), min_value=Decimal("0.001"),
                                max_digits=12, decimal_places=3)
    reason = forms.CharField(max_length=200, label=gettext_lazy("Reason"))
    confirm = forms.BooleanField(label=gettext_lazy("I understand that these Chinese Boules will be permanently retired."))


def offer_rows(qs):
    return [{"offer": offer, "price": credits(offer.price_units),
             "sponsor_credit": credits(offer.sponsor_credit_units),
             "remaining_sponsor_credit": credits(offer.sponsor_credit_units * offer.available_quantity if offer.cb_purchase_enabled else 0),
             "revision": offer.updated_at.isoformat(), "order_id": uuid.uuid4(),
             "discount_prices": [{"name": label, "price": value,
                 "saving": offer.euro_price - value if offer.euro_price is not None and value is not None else None}
                 for label, value in (("Bronze", offer.bronze_price), ("Silver", offer.silver_price), ("Gold", offer.gold_price))]}
            for offer in qs]


def order_rows(qs):
    return [{"order": order, "price": credits(order.price_units),
             "sponsor_credit": credits(order.sponsor_credit_units)} for order in qs]


@require_GET
def wallet(request):
    player = _pilot_player(request)
    summary = private_wallet_summary(player.pk)
    if summary is None:
        raise Http404
    entries = LedgerEntry.objects.filter(wallet__player=player).select_related(
        "transaction").order_by("-transaction__created_at", "-pk")[:30]
    history = [{"entry": entry, "amount": credits(entry.delta_units)}
               for entry in entries]
    return render(request, "community/wallet.html", {
        "player": player, "community_wallet": summary, "history": history,
        **contribution_context(),
    })


@require_GET
def market(request):
    player = _pilot_player(request)
    now = timezone.now()
    offers = MarketOffer.objects.filter(is_active=True, available_quantity__gt=0).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)).filter(
        Q(sponsor__isnull=True) | Q(sponsor__is_active=True)).filter(
        Q(cb_purchase_enabled=True) | Q(euro_price__isnull=False)).select_related("sponsor")
    category = request.GET.get("category", "")
    if category in MarketOffer.Category.values:
        offers = offers.filter(category=category)
    business_category = request.GET.get("business_category", "")
    if business_category in BusinessCategory.Key.values:
        offers = offers.filter(sponsor__categories__key=business_category)
    balance = _balance(player)
    return render(request, "community/market.html", {
        "rows": offer_rows(offers), "balance": balance, "manager": is_manager(player.pk),
        **contribution_context(),
        "can_deliver": can_confirm_delivery(player.pk),
        "categories": MarketOffer.Category.choices, "category": category,
        "business_categories": BusinessCategory.Key.choices, "business_category": business_category,
    })


@csrf_protect
@require_POST
def buy(request, offer_id):
    player = _pilot_player(request)
    form = BuyForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Invalid purchase. Please review the offer again."))
        return redirect("community:market")
    try:
        purchase(buyer_id=player.pk, offer_id=offer_id, **form.cleaned_data)
        messages.success(request, _("Purchase recorded. The community will arrange delivery."))
        return redirect("community:market_orders")
    except EconomyError as exc:
        messages.error(request, _(str(exc)))
        return redirect("community:market")


@require_GET
def orders(request):
    player = _pilot_player(request)
    return render(request, "community/market_orders.html", {
        "rows": order_rows(MarketOrder.objects.filter(buyer=player)),
        "balance": _balance(player),
    })


@never_cache
@require_GET
def collection_qr(request, order_id):
    player = _pilot_player(request)
    order = get_object_or_404(MarketOrder, pk=order_id, buyer=player,
                              status=MarketOrder.Status.PENDING)
    from pfc_core.qr_utils import render_qr_data_uri
    return render(request, "community/market_collection.html", {
        "order": order, "price": credits(order.price_units),
        "qr_image": render_qr_data_uri(issue_collection_token(order)),
        "minutes": QR_MAX_AGE_SECONDS // 60,
    })


@never_cache
@require_GET
def collection_desk(request):
    _delivery_actor(request)
    return render(request, "community/market_collection_desk.html")


@never_cache
@csrf_protect
@require_POST
def collection_preview(request):
    actor = _delivery_actor(request)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError
        order = preview_collection(actor_id=actor.pk, token=payload.get("token"))
    except (EconomyError, ValueError, UnicodeDecodeError) as exc:
        return JsonResponse({"ok": False, "error": str(exc) if isinstance(exc, EconomyError)
                             else "Invalid QR request"}, status=400)
    return JsonResponse({
        "ok": True, "player_name": order.buyer.name,
        "team_name": f"{order.title_snapshot} · {credits(order.price_units):f} CB",
    })


@csrf_protect
@require_POST
def collection_confirm(request):
    actor = _delivery_actor(request)
    try:
        redeem_collection(actor_id=actor.pk, token=request.POST.get("token"))
        messages.success(request, _("Delivery confirmed by QR."))
    except EconomyError as exc:
        messages.error(request, _(str(exc)))
    return redirect("community:market_manage" if is_manager(actor.pk)
                    else "community:market_collection_desk")


@require_GET
def manage(request):
    actor = _manager(request)
    from .admin_grants import can_grant
    totals = {key: credits(value) for key, value in treasury_summary().items()}
    burns = [{"burn": row, "amount": credits(row.units)} for row in
             TreasuryBurn.objects.select_related("actor").all().order_by("-created_at")[:20]]
    return render(request, "community/market_manage.html", {
        "offers": offer_rows(MarketOffer.objects.select_related("sponsor")),
        "pending": order_rows(MarketOrder.objects.filter(status=MarketOrder.Status.PENDING).select_related("buyer")),
        "closed": order_rows(MarketOrder.objects.exclude(status=MarketOrder.Status.PENDING)
                             .select_related("buyer", "closed_by", "closed_by_sponsor")[:100]),
        "totals": totals, "can_grant": can_grant(actor.pk), "burns": burns, "burn_form": BurnForm(initial={"burn_id": uuid.uuid4()}),
    })


@never_cache
@require_GET
def manage_business_categories(request):
    _manager(request)
    context = directory_context(
        request, Sponsor.objects.prefetch_related("categories"),
        search_fields=("name", "public_address"), page_size=30,
    )
    return render(request, "community/market_business_categories.html", context)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def edit_business_categories(request, business_id):
    actor = _manager(request)
    business = get_object_or_404(Sponsor, pk=business_id)
    form = BusinessCategoriesForm(
        request.POST if request.method == "POST" else None,
        initial={"categories": list(business.categories.values_list("pk", flat=True))},
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                require_manager(actor.pk)
                locked = get_object_or_404(Sponsor.objects.select_for_update(), pk=business_id)
                # Change the business taxonomy only, not the offer, wallet or access.
                locked.categories.set(form.cleaned_data["categories"])
            messages.success(request, _("Business categories saved."))
            return redirect("community:business_categories_edit", business_id=business.pk)
        except EconomyError as exc:
            form.add_error(None, _(str(exc)))
    return render(request, "community/market_business_categories.html", {
        "business": business, "form": form,
    })


@csrf_protect
@require_http_methods(["GET", "POST"])
def offer_editor(request, offer_id=None):
    player = _manager(request)
    offer = get_object_or_404(MarketOffer, pk=offer_id) if offer_id else None
    zone = pilot_config()[2]
    initial = {"cb_purchase_enabled": "yes"}
    if offer:
        initial = {"sponsor": offer.sponsor_id, "title": offer.title, "category": offer.category, "description": offer.description,
                   "price": credits(offer.price_units), "quantity": offer.available_quantity,
                   "cb_purchase_enabled": "yes" if offer.cb_purchase_enabled else "no",
                   **{field: getattr(offer, field) for field in ("euro_price", "bronze_price", "silver_price", "gold_price")},
                   "sponsor_credit": credits(offer.sponsor_credit_units),
                   "collective_enabled": offer.collective_enabled, "reservation_required": offer.reservation_required,
                   "is_active": offer.is_active, "revision": offer.updated_at.isoformat(),
                   "old_quantity": offer.available_quantity,
                   "expiry": offer.expires_at.astimezone(zone).date() if offer.expires_at else None}
    form = OfferForm(request.POST if request.method == "POST" else None, request.FILES or None,
                     initial=initial, offer=offer)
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
                sponsor = data["sponsor"]
                sponsor_id = sponsor.pk if sponsor else None
                if offer_id and offer.sponsor_id != sponsor_id and (offer.orders.exists() or offer.tournamentprizeplan_set.exists()):
                    raise EconomyError("Sponsor cannot change after the first purchase or prize reservation.")
                if sponsor and not sponsor.is_active and data["is_active"]:
                    raise EconomyError("An inactive Sponsor cannot publish an offer.")
                validate_allocation(offer, sponsor_id, data["quantity"], data["category"])
                offer.sponsor = sponsor
                offer.sponsor_credit_units = int((data["sponsor_credit"] or 0) * UNITS_PER_CREDIT)
                offer.title = data["title"]
                offer.description = data["description"]
                offer.category = data["category"]
                offer.cb_purchase_enabled = data["cb_purchase_enabled"]
                offer.price_units = int(data["price"] * UNITS_PER_CREDIT) if data["price"] is not None else None
                for field in ("euro_price", "bronze_price", "silver_price", "gold_price"):
                    setattr(offer, field, data[field])
                offer.available_quantity = data["quantity"]
                offer.collective_enabled = data["collective_enabled"]
                offer.reservation_required = data["reservation_required"]
                offer.is_active = data["is_active"]
                offer.expires_at = datetime.combine(data["expiry"], time.max, tzinfo=zone) if data["expiry"] else None
                offer.updated_by = player
                if data["image"]:
                    offer.image = data["image"]
                elif data["remove_image"]:
                    offer.image = ""
                offer.save()
            messages.success(request, _("Offer saved."))
            return redirect("community:market_manage")
        except (EconomyError, ValueError) as exc:
            form.add_error(None, _(str(exc)))
    return render(request, "community/market_offer_editor.html", {"offer": offer, "form": form})


@csrf_protect
@require_POST
def order_action(request, order_id):
    player = _manager(request)
    try:
        action = request.POST.get("action")
        reason = request.POST.get("reason", "").strip()
        if action == "deliver":
            if not reason:
                raise EconomyError("Manual delivery reason required; use QR when possible")
            reason = "Manual: " + reason[:192]
        close_order(actor_id=player.pk, order_id=order_id, action=action, reason=reason)
        messages.success(request, _("Order updated."))
    except EconomyError as exc:
        messages.error(request, _(str(exc)))
    return redirect("community:market_manage")


@csrf_protect
@require_POST
def burn(request):
    player = _manager(request)
    form = BurnForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Enter a valid amount, reason and confirmation."))
    else:
        try:
            data = form.cleaned_data
            burn_credits(actor_id=player.pk, burn_id=data["burn_id"],
                         units=int(data["amount"] * UNITS_PER_CREDIT), reason=data["reason"])
            messages.success(request, _("Chinese Boules permanently retired."))
        except EconomyError as exc:
            messages.error(request, _(str(exc)))
    return redirect("community:market_manage")
