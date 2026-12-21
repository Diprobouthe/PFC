import uuid
from django import forms
from django.contrib import messages
from django.db import IntegrityError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from invites.views import _get_current_player

from . import remote_discount
from .models import MarketOffer, RemoteDiscountRequest
from .services import EconomyError
from .task_views import _pilot_player


class RequestForm(forms.Form):
    request_id = forms.UUIDField(widget=forms.HiddenInput)
    pass_id = forms.UUIDField(widget=forms.HiddenInput)
    expected_price = forms.DecimalField(max_digits=10, decimal_places=2, widget=forms.HiddenInput)
    terms = forms.CharField(max_length=500, label=_("Agreed reservation details"),
                            widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}))


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def start(request, offer_id):
    player = _pilot_player(request)
    offer = get_object_or_404(MarketOffer.objects.select_related("sponsor__messaging_representative"),
        pk=offer_id, reservation_required=True, is_active=True, sponsor__is_active=True)
    form = None
    if request.method == "POST":
        form = RequestForm(request.POST)
        if form.is_valid():
            try:
                # The service validates ownership, price, availability and exact retries.
                result = remote_discount.create_request(player_id=player.pk,
                    offer_id=offer.pk, **form.cleaned_data)
                return redirect("community:remote_discount_detail", request_id=result.pk)
            except (EconomyError, IntegrityError) as exc:
                form.add_error(None, str(exc) if isinstance(exc, EconomyError) else _("Request already submitted. Refresh the page."))
    choices = remote_discount.available_pass_options(player_id=player.pk, offer=offer, now=timezone.now())
    selected_id = request.POST.get("pass_id") if form is not None else request.GET.get("pass_id")
    selected = next((row for row in choices if str(row["pass"].pk) == selected_id), None)
    if form is None and not selected_id and len(choices) == 1:
        selected = choices[0]
    if form is None and selected:
        form = RequestForm(initial={"request_id": uuid.uuid4(), "pass_id": selected["pass"].pk,
                                    "expected_price": selected["price"]})
    return render(request, "community/remote_discount_start.html", {
        "offer": offer, "choices": choices, "selected": selected, "form": form,
        "representative": offer.sponsor.messaging_representative,
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def detail(request, request_id):
    player = _get_current_player(request)
    if not player:
        raise Http404
    item = get_object_or_404(RemoteDiscountRequest.objects.select_related(
        "invitation", "privilege", "sponsor", "offer"), pk=request_id)
    buyer = player.pk == item.privilege.player_id
    recipient = player.pk == item.invitation.recipient_id
    representative = recipient and player.pk == item.sponsor.messaging_representative_id
    if not (buyer or recipient):
        raise Http404
    if request.method == "POST":
        try:
            remote_discount.respond(request_id=item.pk, actor_id=player.pk, action=request.POST.get("action"))
        except EconomyError as exc:
            messages.error(request, str(exc))
        return redirect("community:remote_discount_detail", request_id=item.pk)
    return render(request, "community/remote_discount_detail.html", {
        "item": item, "state": item.effective_status, "buyer": buyer,
        "representative": representative,
        "peer": item.invitation.recipient if buyer else item.invitation.sender,
    })
