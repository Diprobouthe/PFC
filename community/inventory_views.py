"""Private minimal stock desk. Staff adjust stock; owners manage catalogue/linkage."""
import uuid
from django import forms
from django.contrib import messages
from django.db.models import Q, Case, When, Value, BooleanField
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_GET
from .market_views import _manager, StyledForm, OfferForm
from .partner_views import _access
from .partner_access import session_matches, owner_matches
from .models import InventoryItem, InventoryMovement, MarketOffer
from .services import EconomyError
from . import inventory_services as stock


class ItemForm(StyledForm):
    event_id = forms.UUIDField(widget=forms.HiddenInput, required=False)
    name = forms.CharField(max_length=100, label=gettext_lazy("Product name"))
    variant = forms.CharField(max_length=100, required=False, label=gettext_lazy("Size / variant"))
    quantity = forms.IntegerField(min_value=0, max_value=1000000, required=False, label=gettext_lazy("Available quantity"))
    image = forms.ImageField(required=False, label=gettext_lazy("Optional photo"))
    remove_image = forms.BooleanField(required=False, label=gettext_lazy("Remove image"))

    def clean_image(self):
        image = OfferForm.clean_image(self)
        return image.read() if image else None


class AdjustForm(forms.Form):
    event_id = forms.UUIDField()
    item = forms.UUIDField()
    delta = forms.IntegerField(required=False, min_value=-1000000, max_value=1000000)
    quantity = forms.IntegerField(required=False, min_value=0, max_value=stock.MAX_QUANTITY)
    expected = forms.IntegerField(required=False, min_value=0, max_value=stock.MAX_QUANTITY)


def _identity(request, link_id):
    if link_id is None:
        actor = _manager(request)
        return None, actor.pk, None, True, "πετΑ"
    access = _access(link_id)
    if not session_matches(request.session, access) or not access.sponsor.has_advanced:
        raise Http404
    return access.sponsor_id, None, access.pk, owner_matches(request.session, access), access.sponsor.name


def _url(link_id, photo=None):
    if photo is not None:
        return reverse("community:partner_inventory_photo", args=[link_id, photo]) if link_id else reverse("community:inventory_photo", args=[photo])
    return reverse("community:partner_inventory", args=[link_id]) if link_id else reverse("community:inventory")


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def desk(request, link_id=None):
    sponsor_id, actor_id, access_id, owner, name = _identity(request, link_id)
    qs = InventoryItem.objects.filter(sponsor_id=sponsor_id)
    url = _url(link_id)
    form = ItemForm(initial={"event_id": uuid.uuid4(), "quantity": 0})
    editing = None
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "adjust":
                adjustment = AdjustForm(request.POST)
                if not adjustment.is_valid():
                    raise EconomyError("Invalid inventory quantity")
                data = adjustment.cleaned_data
                stock.adjust(sponsor_id=sponsor_id, item_id=data["item"], event_id=data["event_id"],
                    delta=data["delta"], quantity=data["quantity"], expected=data["expected"],
                    actor_id=actor_id, access_id=access_id)
            elif action in ("create", "edit", "link", "allocate"):
                if not owner:
                    raise Http404
                if action == "allocate":
                    stock.allocate(sponsor_id=sponsor_id, item_id=uuid.UUID(request.POST.get("item", "")),
                        quantity=int(request.POST.get("quantity", "")), expected=int(request.POST.get("expected", "")))
                elif action == "link":
                    stock.link_offer(sponsor_id=sponsor_id, item_id=uuid.UUID(request.POST.get("item", "")),
                        offer_id=uuid.UUID(request.POST.get("offer", "")))
                else:
                    form = ItemForm(request.POST, request.FILES)
                    if action == "edit":
                        editing = get_object_or_404(qs.defer("image"), pk=uuid.UUID(request.POST.get("item", "")))
                        form.fields.pop("quantity")
                        form.fields.pop("event_id")
                    if not form.is_valid():
                        raise EconomyError("Review inventory product details")
                    data = form.cleaned_data
                    if action == "create":
                        if data["event_id"] is None or data["quantity"] is None:
                            raise EconomyError("Invalid inventory quantity")
                        stock.create_item(sponsor_id=sponsor_id, name=data["name"], variant=data["variant"],
                            quantity=data["quantity"], image=data["image"], actor_id=actor_id,
                            access_id=access_id, event_id=data["event_id"])
                    else:
                        stock.edit_item(sponsor_id=sponsor_id, item_id=editing.pk, name=data["name"],
                            variant=data["variant"], image=data["image"], remove_image=data["remove_image"])
            else:
                raise EconomyError("Invalid request.")
            return redirect(url)
        except (EconomyError, ValueError, TypeError) as exc:
            messages.error(request, _(str(exc)) if isinstance(exc, EconomyError) else _("Invalid request."))
    elif owner and request.GET.get("edit"):
        try:
            editing = get_object_or_404(qs.defer("image"), pk=uuid.UUID(request.GET["edit"]))
        except ValueError:
            raise Http404
        form = ItemForm(initial={"name": editing.name, "variant": editing.variant})
        form.fields.pop("quantity")
        form.fields.pop("event_id")
    query = request.GET.get("q", "").strip()[:100]
    items = qs
    if query:
        items = items.filter(Q(name__icontains=query) | Q(variant__icontains=query))
    rows = []
    for item in items.defer("image").annotate(has_photo=Case(
            When(image__isnull=False, then=Value(True)), default=Value(False),
            output_field=BooleanField())).select_related("market_offer"):
        offer = getattr(item, "market_offer", None)
        rows.append({"item": item, "offer": offer, "photo_url": _url(link_id, item.pk),
                     "minus_id": uuid.uuid4(), "plus_id": uuid.uuid4(), "set_id": uuid.uuid4()})
    offers = MarketOffer.objects.filter(sponsor_id=sponsor_id, inventory_item__isnull=True,
        category=MarketOffer.Category.PRODUCT).order_by("title") if owner else []
    history = InventoryMovement.objects.filter(item__sponsor_id=sponsor_id).select_related(
        "item", "actor").defer("item__image").order_by("-created_at")[:30]
    response = render(request, "community/inventory.html", {
        "provider": name, "owner": owner, "link_id": link_id, "url": url, "rows": rows,
        "form": form, "editing": editing, "offers": offers, "history": history, "query": query,
    })
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@require_GET
def photo(request, item_id, link_id=None):
    sponsor_id, _, _, _, _ = _identity(request, link_id)
    item = get_object_or_404(InventoryItem.objects.filter(sponsor_id=sponsor_id), pk=item_id)
    if item.image is None:
        raise Http404
    response = HttpResponse(bytes(item.image), content_type="image/jpeg")
    response["X-Content-Type-Options"] = "nosniff"
    return response
