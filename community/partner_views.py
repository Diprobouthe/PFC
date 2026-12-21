"""Dedicated PIN-scoped partner redemption desk and read-only wallet."""
import json
import uuid
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.debug import sensitive_post_parameters
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy
from django.utils import timezone
from teams.models import Player
from .integration import pilot_config
from .sponsor_services import grant_player, impact_rows, owner_wallet
from .models import LedgerEntry, MarketOrder, SponsorAccess, Wallet
from .partner_access import (authenticate_partner, grant_session, session_matches, SESSION_KEY,
    authenticate_owner, grant_owner_session, owner_matches, OWNER_SESSION_KEY)
from .market_redemption import preview_partner_collection, redeem_partner_collection
from .services import EconomyError, UNITS_PER_CREDIT, require_enabled
from .treasury_services import contribute_sponsor, treasury_context
from .treasury_views import ContributionForm
from .inventory_services import discount_product_offers
from . import discount_redemption, representative_services
from .discount_services import issuance_enabled
from django.views.decorators.http import require_GET


class SponsorshipForm(forms.Form):
    grant_id = forms.UUIDField()
    player_id = forms.IntegerField(min_value=1)
    amount = forms.DecimalField(min_value=Decimal("0.001"), max_digits=12, decimal_places=3)
    confirm = forms.BooleanField(required=True)


def _access(link_id):
    try:
        require_enabled()
    except EconomyError:
        raise Http404
    return get_object_or_404(SponsorAccess.objects.select_related("sponsor"),
        link_id=link_id, sponsor__is_active=True)


def _render(request, access, error=""):
    allowed = session_matches(request.session, access)
    owner = owner_matches(request.session, access)
    context = {
        "sponsor": access.sponsor, "link_id": access.link_id,
        "authorized": allowed, "error": error, "enabled": bool(access.pin_hash),
        "owner": owner, "owner_enabled": bool(access.owner_pin_hash),
        "owner_prompt": allowed and (request.GET.get("owner") == "1" or request.POST.get("action") == "owner_login"),
        "preview_url": reverse("community:partner_preview", args=[access.link_id]),
        "confirm_url": reverse("community:partner_confirm", args=[access.link_id]),
        "discount_enabled": issuance_enabled(sponsor_id=access.sponsor_id),
    }
    if owner:
        context.update(owner_wallet(access.sponsor_id))
        context["representative_request"] = representative_services.pending_invitations().filter(
            sponsor_id=access.sponsor_id).select_related("player").first()
        rep_query = request.GET.get("rep_q", "").strip()[:100]
        context["rep_query"] = rep_query
        context["representative_players"] = (
            representative_services.registered_players().filter(name__icontains=rep_query)
                .exclude(pk=access.sponsor.messaging_representative_id).select_related("team")
                .order_by("name", "pk")[:25] if len(rep_query) >= 2 else [])
        context["impact_rows"] = impact_rows()
        context["player_sponsorship_enabled"] = access.player_sponsorship_enabled
        context["grant_id"] = uuid.uuid4()
        query = request.GET.get("q", "").strip()[:100]
        context["query"] = query
        config = pilot_config()
        context["players"] = (Player.objects.filter(pk__in=config[0], name__icontains=query)
                              .order_by("name", "pk")[:25]
                              if access.player_sponsorship_enabled and config and len(query) >= 2 else [])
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
            request.session.pop(OWNER_SESSION_KEY, None)
            return redirect("community:partner", link_id=link_id)
        if request.POST.get("action") == "owner_logout":
            request.session.pop(OWNER_SESSION_KEY, None)
            return redirect("community:partner", link_id=link_id)
        if request.POST.get("action") == "owner_login":
            if not session_matches(request.session, access):
                return redirect("community:partner", link_id=link_id)
            verified = authenticate_owner(link_id, request.POST.get("pin", ""))
            if verified and session_matches(request.session, verified):
                grant_owner_session(request, verified)
                return redirect("community:partner", link_id=link_id)
            return _render(request, access, _("Incorrect Owner PIN or temporarily locked."))
        if request.POST.get("action") in ("representative_invite", "representative_cancel", "representative_revoke"):
            if not owner_matches(request.session, access):
                return JsonResponse({"error": _("Owner access required.")}, status=403)
            action = request.POST["action"].removeprefix("representative_")
            try:
                player_id = None
                if action == "invite":
                    candidate = forms.IntegerField(min_value=1, max_value=2147483647)
                    player_id = candidate.clean(request.POST.get("player_id"))
                representative_services.owner_action(access_id=access.pk, version=access.version,
                    owner_version=access.owner_version, action=action, player_id=player_id)
                messages.success(request, _("Representative request updated."))
            except (EconomyError, forms.ValidationError) as exc:
                messages.error(request, str(exc))
            return redirect("community:partner", link_id=link_id)
        if request.POST.get("action") == "sponsor_player":
            if not owner_matches(request.session, access):
                return JsonResponse({"error": _("Owner access required.")}, status=403)
            form = SponsorshipForm(request.POST)
            if not form.is_valid():
                messages.error(request, _("Confirm a valid player sponsorship."))
            else:
                try:
                    grant_player(access_id=access.pk, version=access.version,
                        owner_version=access.owner_version, grant_id=form.cleaned_data["grant_id"],
                        player_id=form.cleaned_data["player_id"], units=int(form.cleaned_data["amount"] * UNITS_PER_CREDIT))
                    messages.success(request, _("Player sponsorship recorded."))
                except EconomyError as exc:
                    messages.error(request, _(str(exc)))
            return redirect("community:partner", link_id=link_id)
        if request.POST.get("action") == "contribute":
            if not owner_matches(request.session, access):
                return JsonResponse({"error": _("Owner access required.")}, status=403)
            form = ContributionForm(request.POST)
            if not form.is_valid():
                messages.error(request, _("Enter a valid CB contribution."))
            else:
                try:
                    contribute_sponsor(access_id=access.pk, version=access.version,
                        owner_version=access.owner_version, contribution_id=form.cleaned_data["contribution_id"], units=form.units())
                    messages.success(request, _("Community contribution recorded."))
                except EconomyError as exc:
                    messages.error(request, _(str(exc)))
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


@never_cache
@require_GET
def discount_desk(request, link_id):
    access = _access(link_id)
    if not session_matches(request.session, access):
        return redirect("community:partner", link_id=link_id)
    if not issuance_enabled(sponsor_id=access.sponsor_id):
        raise Http404
    response = render(request, "community/partner_discount_desk.html", {
        "sponsor": access.sponsor, "link_id": link_id,
        "stock_offers": discount_product_offers(access.sponsor_id),
        "preview_url": reverse("community:partner_discount_preview", args=[link_id]),
        "confirm_url": reverse("community:partner_discount_confirm", args=[link_id]),
        "recent_uses": access.sponsor.discount_uses.filter(redeemed_at__isnull=False)
            .select_related("privilege").order_by("-redeemed_at")[:20],
    })
    # Keep the private partner link out of cross-origin referrers without
    # suppressing Origin on the same-origin confirmation form POST.
    response["Referrer-Policy"] = "same-origin"
    return response


@never_cache
@csrf_protect
@sensitive_post_parameters("token")
@require_POST
def discount_preview(request, link_id):
    access = _access(link_id)
    if not session_matches(request.session, access):
        return JsonResponse({"ok": False, "error": _("Sign in again.")}, status=403)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError
        qr, total, partner, confirmation = discount_redemption.preview(
            access_id=access.pk, version=access.version, token=payload.get("token"), offer_id=payload.get("offer_id"))
    except (EconomyError, ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": _("Invalid or unavailable privilege QR for this partner.")}, status=400)
    def count(value):
        return str(value) if value is not None else _("Unlimited")
    product = discount_product_offers(access.sponsor_id).filter(pk=payload["offer_id"]).first() if payload.get("offer_id") else None
    product_label = f" · {product.title}" if product else ""
    return JsonResponse({"ok": True, "player_name": qr.privilege.player.name,
        "team_name": f"{qr.privilege.get_tier_display()} · {_('Remaining uses')}: {count(total)} · {_('Here')}: {count(partner)}{product_label}",
        "confirmation": confirmation})


@never_cache
@csrf_protect
@sensitive_post_parameters("confirmation")
@require_POST
def discount_confirm(request, link_id):
    access = _access(link_id)
    if not session_matches(request.session, access):
        return redirect("community:partner", link_id=link_id)
    if not issuance_enabled(sponsor_id=access.sponsor_id):
        raise Http404
    try:
        discount_redemption.redeem(access_id=access.pk, version=access.version,
                                    confirmation=request.POST.get("confirmation"))
        messages.success(request, _("Privilege use confirmed."))
    except EconomyError:
        messages.error(request, _("Invalid, expired or already used privilege QR."))
    return redirect("community:partner_discount", link_id=link_id)
