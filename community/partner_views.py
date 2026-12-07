"""Dedicated PIN-scoped partner redemption desk and read-only wallet."""
import json
import uuid
from decimal import Decimal
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.debug import sensitive_post_parameters
from django.urls import reverse
from django.utils.translation import gettext as _
from .models import LedgerEntry, MarketOrder, SponsorAccess, Wallet
from .partner_access import authenticate_partner, grant_session, session_matches, SESSION_KEY
from .market_redemption import preview_partner_collection, redeem_partner_collection
from .services import EconomyError, UNITS_PER_CREDIT, require_enabled
from .treasury_services import contribute_sponsor, treasury_context
from .treasury_views import ContributionForm


def _access(link_id):
    try:
        require_enabled()
    except EconomyError:
        raise Http404
    return get_object_or_404(SponsorAccess.objects.select_related("sponsor"),
        link_id=link_id, sponsor__is_active=True)


def _render(request, access, error=""):
    allowed = session_matches(request.session, access)
    context = {
        "sponsor": access.sponsor, "link_id": access.link_id,
        "authorized": allowed, "error": error, "enabled": bool(access.pin_hash),
        "preview_url": reverse("community:partner_preview", args=[access.link_id]),
        "confirm_url": reverse("community:partner_confirm", args=[access.link_id]),
    }
    if allowed:
        wallet = Wallet.objects.filter(sponsor_id=access.sponsor_id, kind=Wallet.Kind.SPONSOR).first()
        context["contribution_id"] = uuid.uuid4()
        context["treasury"] = treasury_context()
        context["wallet_balance"] = Decimal(wallet.balance_units if wallet else 0) / UNITS_PER_CREDIT
        context["recent_credits"] = []
        if wallet:
            entries = list(LedgerEntry.objects.filter(
                wallet=wallet, delta_units__gt=0, transaction__reason="sponsor_delivery",
                transaction__source_type="market_order",
            ).select_related("transaction").order_by("-transaction__created_at", "-pk")[:10])
            titles = {str(order.pk): order.title_snapshot for order in MarketOrder.objects.filter(
                sponsor_id=access.sponsor_id, status=MarketOrder.Status.DELIVERED,
                pk__in=[entry.transaction.source_id for entry in entries],
            )}
            context["recent_credits"] = [{
                "title": titles.get(entry.transaction.source_id, _("Confirmed delivery")),
                "amount": Decimal(entry.delta_units) / UNITS_PER_CREDIT,
                "created_at": entry.transaction.created_at,
            } for entry in entries]
    response = render(request, "community/partner_desk.html", context)
    response["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@never_cache
@csrf_protect
@sensitive_post_parameters("pin")
@require_http_methods(["GET", "POST"])
def desk(request, link_id):
    access = _access(link_id)
    if request.method == "POST":
        if request.POST.get("action") == "logout":
            request.session.pop(SESSION_KEY, None)
            return redirect("community:partner", link_id=link_id)
        if request.POST.get("action") == "contribute":
            if not session_matches(request.session, access):
                return redirect("community:partner", link_id=link_id)
            form = ContributionForm(request.POST)
            if not form.is_valid():
                messages.error(request, _("Enter a valid CB contribution."))
            else:
                try:
                    contribute_sponsor(access_id=access.pk, version=access.version,
                        contribution_id=form.cleaned_data["contribution_id"], units=form.units())
                    messages.success(request, _("Community contribution recorded."))
                except EconomyError as exc:
                    messages.error(request, str(exc))
            return redirect("community:partner", link_id=link_id)
        if request.POST.get("action") != "login":
            return _render(request, access, _("Invalid request."))
        authorized = authenticate_partner(link_id, request.POST.get("pin", ""))
        if authorized:
            grant_session(request, authorized)
            return redirect("community:partner", link_id=link_id)
        return _render(request, access, _("Incorrect PIN or temporarily locked. Try again later."))
    return _render(request, access)


@never_cache
@csrf_protect
@require_POST
def preview(request, link_id):
    access = _access(link_id)
    if not session_matches(request.session, access):
        return JsonResponse({"ok": False, "error": _("Sign in again.")}, status=403)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError
        order = preview_partner_collection(access_id=access.pk,
            version=access.version, token=payload.get("token"))
    except (EconomyError, ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": _("Invalid or expired coupon for this shop.")}, status=400)
    # Shared scanner displays item and shop, not a customer's private profile.
    return JsonResponse({"ok": True, "player_name": order.title_snapshot,
                         "team_name": order.sponsor_name_snapshot})


@never_cache
@csrf_protect
@require_POST
def confirm(request, link_id):
    access = _access(link_id)
    if not session_matches(request.session, access):
        return redirect("community:partner", link_id=link_id)
    try:
        redeem_partner_collection(access_id=access.pk, version=access.version,
                                  token=request.POST.get("token"))
        messages.success(request, _("Delivery confirmed."))
    except EconomyError:
        messages.error(request, _("Invalid or expired coupon for this shop."))
    return redirect("community:partner", link_id=link_id)
