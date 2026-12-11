"""Manager-only configuration. Issuance and redemption are not enabled in this phase."""
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from .market_views import _manager, StyledForm
from .models import DiscountPolicy
from .services import UNITS_PER_CREDIT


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
        DiscountPolicy.objects.create(tier=data["tier"], cost_units=int(data["cost"] * UNITS_PER_CREDIT),
            duration_days=data["duration_days"], max_uses=data["max_uses"],
            max_uses_per_partner=data["max_uses_per_partner"], enabled=data["enabled"],
            created_by=actor)
        messages.success(request, "New policy revision saved. Previous revisions were not changed.")
        return redirect("community:discount_policies")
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
