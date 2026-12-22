"""Manager configuration and personal privilege preview / issuance."""
import uuid
import json
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.views.decorators.debug import sensitive_post_parameters
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from .market_views import _manager, StyledForm, _balance, offer_rows, credits
from .task_views import _pilot_player
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from .discount_services import (current_policies, redeemable_discount_offers, issuance_enabled,
    issue_pass, publish_policy, pass_usage, active_pass_filter, active_passes, remaining_total)
from .models import DiscountPolicy, DiscountPass, DiscountQR, RemoteDiscountRequest, BusinessCategory
from .inventory_services import discount_product_offers
from . import discount_redemption, discount_rollout, corporate_discount
from .models import DiscountRolloutEvent, Sponsor
from teams.models import Player
from django.utils.translation import gettext as _, gettext_lazy
from .services import UNITS_PER_CREDIT, EconomyError


class PolicyForm(StyledForm):
    tier = forms.ChoiceField(choices=DiscountPolicy.Tier.choices, widget=forms.HiddenInput)
    cost = forms.DecimalField(label=gettext_lazy("Activation cost (CB)"), min_value=Decimal("0.001"),
                              max_digits=12, decimal_places=3)
    duration_days = forms.IntegerField(label=gettext_lazy("Validity (days)"), min_value=1, max_value=36500)
    max_uses = forms.IntegerField(label=gettext_lazy("Total uses (blank = unlimited)"), required=False,
                                 min_value=1, max_value=2147483647)
    max_uses_per_partner = forms.IntegerField(label=gettext_lazy("Uses per partner (blank = unlimited)"), required=False,
                                             min_value=1, max_value=2147483647)
    enabled = forms.BooleanField(label=gettext_lazy("Enabled for future issuance"), required=False)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def policies(request):
    actor = _manager(request)
    bound = PolicyForm(request.POST) if request.method == "POST" else None
    if bound is not None and bound.is_valid():
        data = bound.cleaned_data
        try:
            publish_policy(actor_id=actor.pk, tier=data["tier"], cost_units=int(data["cost"] * UNITS_PER_CREDIT),
                duration_days=data["duration_days"], max_uses=data["max_uses"],
                max_uses_per_partner=data["max_uses_per_partner"], enabled=data["enabled"])
            messages.success(request, _("New policy revision saved. Previous revisions were not changed."))
            return redirect("community:discount_policies")
        except EconomyError as exc:
            bound.add_error(None, _(str(exc)))
    rows = []
    for tier, label in DiscountPolicy.Tier.choices:
        current = DiscountPolicy.objects.filter(tier=tier).first()
        initial = {"tier": tier}
        if current:
            initial.update(cost=Decimal(current.cost_units) / UNITS_PER_CREDIT,
                           duration_days=current.duration_days, max_uses=current.max_uses,
                           max_uses_per_partner=current.max_uses_per_partner, enabled=current.enabled)
        form = bound if bound is not None and bound.data.get("tier") == tier else PolicyForm(initial=initial)
        rows.append({"label": label, "current": current, "form": form})
    return render(request, "community/discount_policies.html", {"rows": rows, "invalid_form": bound})


class IssueForm(forms.Form):
    pass_id = forms.UUIDField()
    policy_id = forms.IntegerField(min_value=1)
    confirm = forms.BooleanField(required=True)


@never_cache
@require_GET
def privileges(request):
    player = _pilot_player(request)
    now = timezone.now()
    balance = _balance(player) or Decimal(0)
    passes = pass_usage(DiscountPass.objects.filter(player=player))
    active = passes.filter(active_pass_filter(now)).prefetch_related(Prefetch(
        "remote_requests", queryset=RemoteDiscountRequest.objects.filter(status="pending", expires_at__gt=now),
        to_attr="current_reservations"))
    rollout = discount_rollout.state()
    offers = offer_rows(redeemable_discount_offers(now, rollout=rollout).prefetch_related("sponsor__categories"))
    available_tiers = {tier["name"] for row in offers for tier in row["discount_prices"]
                       if tier["price"] is not None}
    business_category = request.GET.get("business_category", "")
    if business_category not in BusinessCategory.Key.values:
        business_category = ""
    if business_category:
        offers = [row for row in offers if row["offer"].sponsor_id and any(
            category.key == business_category for category in row["offer"].sponsor.categories.all())]
    tiers = []
    for label, policy in current_policies():
        tiers.append({"label": label, "policy": policy, "cost": credits(policy.cost_units) if policy else None,
                      "pass_id": uuid.uuid4(), "has_offers": label in available_tiers})
    history = Paginator(passes.exclude(active_pass_filter(now)).order_by("-issued_at", "-pk"), 20).get_page(
        request.GET.get("history_page"))
    def pass_row(p):
        remaining = remaining_total(p, p.confirmed_uses)
        return {"pass": p, "cost": credits(p.cost_units), "remaining": remaining,
                "exhausted": remaining == 0}
    active_rows = [{**pass_row(p), "pending_remote": next(iter(p.current_reservations), None)} for p in active]
    first, _ = corporate_discount.month_window(now)
    corporate_rows = []
    for business in Sponsor.objects.filter(is_active=True, corporate_discount_enabled=True, messaging_representative=player):
        corporate_pass = pass_usage(DiscountPass.objects.filter(business=business, business_period=first.date())).first()
        corporate_rows.append({"business": business, "pass": corporate_pass,
            "remaining": remaining_total(corporate_pass, corporate_pass.confirmed_uses) if corporate_pass else None,
            "enabled": issuance_enabled(player_id=player.pk, sponsor_id=business.pk, rollout=rollout)})
    # Pick the offer first, then the exact active pass (including same-tier passes).
    candidates = [p for p in active_rows if not p["pending_remote"] and not p["exhausted"]
                  and issuance_enabled(player_id=player.pk, rollout=rollout)]
    candidates += [{"pass": row["pass"], "remaining": row["remaining"]} for row in corporate_rows
                   if row["pass"] and row["enabled"] and row["remaining"] != 0
                   and row["pass"].issued_at <= now < row["pass"].expires_at]
    partner_remaining = {}
    for row in offers:
        offer = row["offer"]
        row["qr_choices"] = []
        if offer.reservation_required:
            continue
        for candidate in candidates:
            privilege = candidate["pass"]
            price = getattr(offer, f"{privilege.tier}_price")
            if price is None or (privilege.business_id and
                    (offer.sponsor_id is None or offer.sponsor_id == privilege.business_id)):
                continue
            key = (privilege.pk, offer.sponsor_id)
            if key not in partner_remaining:
                partner_remaining[key] = discount_redemption.remaining(privilege, offer.sponsor_id,
                    internal=offer.sponsor_id is None)[1]
            if partner_remaining[key] == 0:
                continue
            row["qr_choices"].append({**candidate, "price": price})
    return render(request, "community/discount_privileges.html", {
        "tiers": tiers, "rows": offers, "balance": balance, "active_rows": active_rows,
        "corporate_rows": corporate_rows,
        "history": [pass_row(p) for p in history], "history_page": history,
        "business_categories": BusinessCategory.Key.choices, "business_category": business_category,
        "issuance_enabled": issuance_enabled(player_id=player.pk, rollout=rollout),
        "testing_mode": rollout.mode == discount_rollout.Mode.TESTING and issuance_enabled(player_id=player.pk, rollout=rollout),
    })


@never_cache
@csrf_protect
@require_POST
def activate(request):
    player = _pilot_player(request)
    form = IssueForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Review the privilege terms and confirm activation."))
    else:
        try:
            issue_pass(player_id=player.pk, pass_id=form.cleaned_data["pass_id"],
                       policy_id=form.cleaned_data["policy_id"])
            messages.success(request, _("Privilege activated."))
        except EconomyError as exc:
            messages.error(request, _(str(exc)))
    return redirect("community:discount_privileges")


@never_cache
@csrf_protect
@require_POST
def claim_corporate(request, business_id):
    player = _pilot_player(request)
    try:
        corporate_discount.claim(player_id=player.pk, business_id=business_id)
        messages.success(request, _("Corporate privilege activated."))
    except EconomyError as exc:
        messages.error(request, _(str(exc)))
    return redirect("community:discount_privileges")


@never_cache
@csrf_protect
@require_POST
def generate_qr(request, pass_id):
    return _generate_selected_qr(request, pass_id, request.POST.get("offer_id", ""))


def _generate_selected_qr(request, pass_id, offer_id):
    player = _pilot_player(request)
    try:
        qr = discount_redemption.issue_qr(player_id=player.pk, pass_id=pass_id,
            offer_id=offer_id)
    except EconomyError as exc:
        messages.error(request, _(str(exc)))
        return redirect("community:discount_privileges")
    from pfc_core.qr_utils import render_qr_data_uri
    response = render(request, "community/discount_qr.html", {
        "privilege": qr.privilege, "qr": qr,
        "qr_image": render_qr_data_uri(discount_redemption.token_for(qr)),
        "minutes": discount_redemption.QR_SECONDS // 60,
    })
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@csrf_protect
@require_POST
def generate_offer_qr(request, offer_id):
    # Reuse the same authenticated issuance path, not a separate redemption flow.
    try:
        pass_id = uuid.UUID(request.POST.get("pass_id", ""))
    except (ValueError, TypeError, AttributeError):
        messages.error(request, _("No valid privilege"))
        return redirect("community:discount_privileges")
    return _generate_selected_qr(request, pass_id, offer_id)


class RolloutForm(StyledForm):
    mode = forms.ChoiceField(choices=discount_rollout.Mode.choices, label=gettext_lazy("Service mode"))
    players = forms.ModelMultipleChoiceField(queryset=Player.objects.none(),
        required=False, label=gettext_lazy("Testing players"), widget=forms.SelectMultiple(attrs={"size": 8}))
    sponsors = forms.ModelMultipleChoiceField(queryset=Sponsor.objects.none(),
        required=False, label=gettext_lazy("Testing partners"), widget=forms.SelectMultiple(attrs={"size": 6}))
    internal_testing = forms.BooleanField(required=False, label=gettext_lazy("Include πετΑ as a testing provider"))
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    confirm = forms.BooleanField(required=True, label=gettext_lazy("I confirm this mode change and understand that existing privileges keep their original expiry."))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["players"].queryset = discount_rollout.eligible_players()
        self.fields["sponsors"].queryset = discount_rollout.eligible_partners()


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def rollout_settings(request):
    actor = _manager(request)
    current = discount_rollout.state()
    form = RolloutForm(request.POST if request.method == "POST" else None,
        initial={"mode": current.mode, "players": current.player_ids, "sponsors": current.sponsor_ids,
                 "revision": current.revision, "internal_testing": current.internal_testing})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            discount_rollout.configure(actor_id=actor.pk, mode=data["mode"],
                player_ids=[p.pk for p in data["players"]], sponsor_ids=[s.pk for s in data["sponsors"]],
                revision=data["revision"], internal_testing=data["internal_testing"])
            messages.success(request, _("Privilege service settings saved."))
            return redirect("community:discount_rollout")
        except EconomyError as exc:
            form.add_error(None, _(str(exc)))
    return render(request, "community/discount_rollout.html", {
        "form": form, "rollout": current,
        "active_count": active_passes(DiscountPass.objects.all(), timezone.now()).count(),
        "events": DiscountRolloutEvent.objects.select_related("actor")[:15],
    })


@never_cache
@require_GET
def internal_desk(request):
    _manager(request)
    rollout = discount_rollout.state()
    response = render(request, "community/internal_discount_desk.html", {
        "enabled": discount_rollout.allowed(rollout, internal=True),
        "stock_offers": discount_product_offers(None),
        "preview_url": reverse("community:discount_internal_preview"),
        "confirm_url": reverse("community:discount_internal_confirm"),
        "recent_uses": DiscountQR.objects.filter(internal_actor__isnull=False)
            .select_related("privilege", "internal_actor").order_by("-redeemed_at")[:20],
    })
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@csrf_protect
@require_POST
def internal_preview(request):
    actor = _manager(request)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError
        qr, total, partner, confirmation = discount_redemption.preview_internal(
            actor_id=actor.pk, token=payload.get("token"), offer_id=payload.get("offer_id"))
    except (EconomyError, ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": _("Invalid or unavailable privilege QR for πετΑ.")}, status=400)
    def count(value):
        return str(value) if value is not None else _("Unlimited")
    product = qr.selected_offer if qr.selected_offer_id else (
        discount_product_offers(None).filter(pk=payload["offer_id"]).first() if payload.get("offer_id") else None)
    product_label = f" · {product.title}" if product else ""
    from .partner_views import _staff_price_row
    return JsonResponse({"ok": True, "player_name": qr.privilege.holder_name,
        "price_rows": [_staff_price_row(product, qr.privilege.tier)] if product else [],
        "price_selected": product is not None,
        "team_name": f"{qr.privilege.get_tier_display()} · {_('Remaining uses')}: {count(total)} · πετΑ: {count(partner)}{product_label}",
        "confirmation": confirmation})


@never_cache
@csrf_protect
@sensitive_post_parameters("confirmation")
@require_POST
def internal_confirm(request):
    actor = _manager(request)
    try:
        discount_redemption.redeem_internal(actor_id=actor.pk, confirmation=request.POST.get("confirmation"))
        messages.success(request, _("Privilege use confirmed."))
    except EconomyError:
        messages.error(request, _("Invalid, expired or already used privilege QR."))
    return redirect("community:discount_internal_desk")
