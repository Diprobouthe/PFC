"""Manager configuration and personal privilege preview / issuance."""
import uuid
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from .market_views import _manager, StyledForm, _balance, offer_rows, credits
from .task_views import _pilot_player
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from .discount_services import current_policies, discount_offers, issuance_enabled, issue_pass, publish_policy
from .models import DiscountPolicy, DiscountPass
from . import discount_redemption
from django.views.decorators.debug import sensitive_post_parameters
from .services import UNITS_PER_CREDIT, EconomyError


class PolicyForm(StyledForm):
    tier = forms.ChoiceField(choices=DiscountPolicy.Tier.choices, widget=forms.HiddenInput)
    cost = forms.DecimalField(label="Activation cost (CB)", min_value=Decimal("0.001"),
                              max_digits=12, decimal_places=3)
    duration_days = forms.IntegerField(label="Validity (days)", min_value=1, max_value=36500)
    max_uses = forms.IntegerField(label="Total uses (blank = unlimited)", required=False,
                                 min_value=1, max_value=2147483647)
    max_uses_per_partner = forms.IntegerField(label="Uses per partner (blank = unlimited)", required=False,
                                             min_value=1, max_value=2147483647)
    enabled = forms.BooleanField(label="Enabled for future issuance", required=False)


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
            messages.success(request, "New policy revision saved. Previous revisions were not changed.")
            return redirect("community:discount_policies")
        except EconomyError as exc:
            bound.add_error(None, str(exc))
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
    active = DiscountPass.objects.filter(player=player, expires_at__gt=now).first()
    offers = offer_rows(discount_offers(now))
    available_tiers = {tier["name"] for row in offers for tier in row["discount_prices"]
                       if tier["price"] is not None}
    tiers = []
    for label, policy in current_policies():
        tiers.append({"label": label, "policy": policy, "cost": credits(policy.cost_units) if policy else None,
                      "pass_id": uuid.uuid4(), "has_offers": label in available_tiers})
    history = DiscountPass.objects.filter(player=player).order_by("-issued_at", "-pk")[:20]
    return render(request, "community/discount_privileges.html", {
        "tiers": tiers, "rows": offers, "balance": balance, "active": active,
        "history": [{"pass": p, "cost": credits(p.cost_units)} for p in history],
        "issuance_enabled": issuance_enabled(),
        "remaining_uses": discount_redemption.remaining(active)[0] if active else None,
    })


@never_cache
@csrf_protect
@require_POST
def activate(request):
    player = _pilot_player(request)
    form = IssueForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Review the privilege terms and confirm activation.")
    else:
        try:
            issue_pass(player_id=player.pk, pass_id=form.cleaned_data["pass_id"],
                       policy_id=form.cleaned_data["policy_id"])
            messages.success(request, "Privilege activated.")
        except EconomyError as exc:
            messages.error(request, str(exc))
    return redirect("community:discount_privileges")


@never_cache
@csrf_protect
@require_POST
def generate_qr(request, pass_id):
    player = _pilot_player(request)
    try:
        qr = discount_redemption.issue_qr(player_id=player.pk, pass_id=pass_id)
    except EconomyError as exc:
        messages.error(request, str(exc))
        return redirect("community:discount_privileges")
    from pfc_core.qr_utils import render_qr_data_uri
    response = render(request, "community/discount_qr.html", {
        "privilege": qr.privilege, "qr": qr,
        "qr_image": render_qr_data_uri(discount_redemption.token_for(qr)),
        "minutes": discount_redemption.QR_SECONDS // 60,
    })
    response["Referrer-Policy"] = "no-referrer"
    return response
