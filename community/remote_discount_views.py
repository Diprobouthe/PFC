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
from .models import DiscountPass, MarketOffer, RemoteDiscountRequest
from .services import EconomyError
from .task_views import _pilot_player


class RequestForm(forms.Form):
    request_id = forms.UUIDField(widget=forms.HiddenInput)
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
    privilege = DiscountPass.objects.filter(player=player, expires_at__gt=timezone.now()).first()
    price = getattr(offer, f"{privilege.tier}_price") if privilege else None
    if request.method == "POST":
        form = RequestForm(request.POST)
        if privilege and form.is_valid():
            try:
                result = remote_discount.create_request(player_id=player.pk, pass_id=privilege.pk,
                    offer_id=offer.pk, **form.cleaned_data)
                return redirect("community:remote_discount_detail", request_id=result.pk)
            except (EconomyError, IntegrityError) as exc:
                form.add_error(None, str(exc) if isinstance(exc, EconomyError) else _("Request already submitted. Refresh the page."))
    else:
        form = RequestForm(initial={"request_id": uuid.uuid4(), "expected_price": price})
    return render(request, "community/remote_discount_start.html", {
        "offer": offer, "price": price, "form": form,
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
