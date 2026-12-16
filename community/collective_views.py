"""Adapters for the existing Invite Hub, plus private purchase funding pages."""
import uuid
from decimal import Decimal
from django import forms
from django.utils.translation import gettext as _, gettext_lazy
from django.contrib import messages
from django.db import IntegrityError
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from invites.limits import MAX_GROUP_SIZE, valid_recipient_ids
from .models import CollectivePurchase, MarketOffer
from .services import EconomyError, UNITS_PER_CREDIT
from .task_views import _pilot_player, _notify, _notify_task_invites
from .collective_services import available, start_purchase, respond_invite, contribute, cancel, expire_purchases


def cb(units):
    return Decimal(units) / UNITS_PER_CREDIT


def builder_context(request, player):
    if not player:
        raise Http404
    _pilot_player(request)
    try:
        offer_id = uuid.UUID(request.GET["purchase"])
    except (ValueError, KeyError, TypeError):
        raise Http404
    offer = get_object_or_404(MarketOffer, pk=offer_id)
    if not available(offer, offer.updated_at):
        raise Http404
    return {"purchase_offer": offer, "purchase_price": cb(offer.price_units),
            "purchase_id": uuid.uuid4(), "purchase_revision": offer.updated_at.isoformat()}


@csrf_protect
@require_POST
def send_purchase_invites(request, sender, data):
    try:
        raw = data.get("recipient_ids")
        if not valid_recipient_ids(raw, maximum=MAX_GROUP_SIZE - 1):
            raise EconomyError(f"Choose 1–{MAX_GROUP_SIZE - 1} teammates")
        revision = parse_datetime(str(data.get("revision")))
        if revision is None or timezone.is_naive(revision):
            raise EconomyError("Invalid offer revision")
        purchase, invites = start_purchase(actor_id=sender.pk, purchase_id=uuid.UUID(str(data.get("purchase_id"))),
            offer_id=uuid.UUID(str(data.get("offer_id"))), revision=revision, recipients=raw)
    except (EconomyError, ValueError, TypeError, IntegrityError) as exc:
        return JsonResponse({"error": _(str(exc)) if isinstance(exc, EconomyError) else _("Invalid purchase request")}, status=400)
    _notify_task_invites(sender, purchase.session, invites)
    return JsonResponse({"ok": True, "purchase_url": reverse("community:collective_detail", args=[purchase.pk])})


@csrf_protect
@require_POST
def respond_purchase_invite(request, token, accept):
    player = _pilot_player(request)
    try:
        purchase, inv = respond_invite(token=token, actor_id=player.pk, accept=accept)
    except EconomyError as exc:
        return JsonResponse({"error": _(str(exc))}, status=400)
    _notify(purchase.session.creator_id, "invite.accepted" if accept else "invite.rejected",
            {"invite_id": inv.pk, "token": str(inv.token), "recipient_name": player.name,
             "session_id": purchase.session_id, "target_size": purchase.session.target_size,
             "accepted_count": purchase.session.accepted_count})
    return JsonResponse({"ok": True, "status": inv.status,
        "purchase_url": reverse("community:collective_detail", args=[purchase.pk])})


def _visible(player):
    return CollectivePurchase.objects.filter(
        Q(session__creator=player) | Q(session__accepted_players=player)).distinct()


@require_GET
def purchase_list(request):
    player = _pilot_player(request)
    expire_purchases()
    rows = _visible(player).select_related("session", "order").order_by("-created_at")[:100]
    return render(request, "community/collective_list.html", {"rows": rows})


class ContributionForm(forms.Form):
    amount = forms.DecimalField(label=gettext_lazy("Contribution in CB"), min_value=Decimal("0.001"), max_digits=12, decimal_places=3,
                                widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.001"}))
    confirm = forms.BooleanField(label=gettext_lazy("I authorize this amount for this purchase only."))


@csrf_protect
@require_http_methods(["GET", "POST"])
def purchase_detail(request, purchase_id):
    player = _pilot_player(request)
    purchase = get_object_or_404(_visible(player).select_related("session", "order"), pk=purchase_id)
    if purchase.status == CollectivePurchase.Status.OPEN and purchase.deadline <= timezone.now():
        try:
            cancel(purchase_id=purchase.pk)
        except EconomyError:
            pass
        purchase.refresh_from_db()
    session = purchase.session
    member = session.creator_id == player.pk or session.accepted_players.filter(pk=player.pk).exists()
    if not member:
        raise Http404
    if request.method == "POST":
        try:
            if request.POST.get("action") == "cancel":
                cancel(purchase_id=purchase.pk, actor_id=player.pk)
                messages.success(request, _("Purchase cancelled; contributions returned."))
            elif request.POST.get("action") == "contribute":
                form = ContributionForm(request.POST)
                if not form.is_valid():
                    raise EconomyError("Confirm a valid contribution amount")
                contribute(purchase_id=purchase.pk, actor_id=player.pk,
                           units=int(form.cleaned_data["amount"] * UNITS_PER_CREDIT))
                messages.success(request, _("Contribution confirmed."))
            else:
                raise EconomyError("Invalid action")
        except EconomyError as exc:
            messages.error(request, _(str(exc)))
        return redirect("community:collective_detail", purchase_id=purchase.pk)
    contributions = {c.player_id: c.units for c in purchase.contributions.all()}
    remaining = purchase.price_units - sum(contributions.values())
    roster = [{"player": session.creator, "accepted": True, "paid": cb(contributions.get(session.creator_id, 0))}]
    roster += [{"player": inv.recipient, "accepted": inv.status == "accepted", "paid": cb(contributions.get(inv.recipient_id, 0))}
               for inv in session.invitations.select_related("recipient").order_by("pk")]
    open_ = purchase.status == CollectivePurchase.Status.OPEN
    ready = session.status == session.SESSION_COMPLETE
    unpledged = session.target_size - len(contributions)
    suggested = remaining if unpledged <= 1 else remaining // unpledged
    return render(request, "community/collective_detail.html", {
        "purchase": purchase, "roster": roster, "price": cb(purchase.price_units),
        "funded": cb(purchase.price_units - remaining), "remaining": cb(remaining),
        "form": ContributionForm(initial={"amount": cb(suggested)}),
        "can_contribute": open_ and ready and player.pk not in contributions,
        "can_cancel": open_, "is_creator": session.creator_id == player.pk, "ready": ready,
    })
