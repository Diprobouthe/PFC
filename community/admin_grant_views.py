import uuid
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.http import Http404
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from teams.models import Player
from .admin_grants import can_grant, grant_credits
from .integration import pilot_config
from .market_views import StyledForm
from .market_services import treasury_summary
from .models import LedgerEntry
from .services import EconomyError, UNITS_PER_CREDIT
from .task_views import _pilot_player


class GrantForm(StyledForm):
    grant_id = forms.UUIDField(widget=forms.HiddenInput)
    player_id = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    amount = forms.DecimalField(label="Amount (CB)", min_value=Decimal("0.001"), max_digits=12, decimal_places=3)
    reason = forms.CharField(max_length=68)
    confirm = forms.BooleanField(label="Confirm this credit grant")


@csrf_protect
@require_http_methods(["GET", "POST"])
def manage_grants(request):
    actor = _pilot_player(request)
    if not can_grant(actor.pk):
        raise Http404
    config = pilot_config()
    roster = config[0]
    eligible = Player.objects.filter(pk__in=roster).exclude(pk=actor.pk)
    search = request.GET.get("q", "").strip()[:100]
    matches = eligible.filter(name__icontains=search).order_by("name", "pk").values("pk", "name")[:20] if search else []
    selected_id = request.POST.get("player_id") if request.method == "POST" else request.GET.get("player")
    selected = None
    if selected_id:
        try:
            selected = eligible.filter(pk=int(selected_id)).values("pk", "name").first()
        except (ValueError, TypeError, OverflowError):
            pass
    form = GrantForm(request.POST if request.method == "POST" else None,
                     initial={"grant_id": uuid.uuid4(), "player_id": selected["pk"] if selected else None})
    if request.method == "POST" and request.POST.get("source", "treasury") != "treasury":
        form.add_error(None, "Only treasury transfers are allowed.")
    elif request.method == "POST" and form.is_valid() and selected:
        data = form.cleaned_data
        try:
            grant_credits(actor_id=actor.pk, player_id=selected["pk"], grant_id=data["grant_id"],
                          units=int(data["amount"] * UNITS_PER_CREDIT), reason=data["reason"])
            messages.success(request, "Chinese Boules grant recorded.")
            return redirect(reverse("community:manage_grants"))
        except EconomyError as exc:
            form.add_error(None, str(exc))
    rows = LedgerEntry.objects.filter(transaction__source_type="admin_grant", delta_units__gt=0).order_by("-transaction__created_at").values(
        "wallet__player__name", "delta_units", "transaction__reason", "transaction__source_id", "transaction__kind", "transaction__created_at")[:30]
    history = [{"name": r["wallet__player__name"], "amount": Decimal(r["delta_units"])/UNITS_PER_CREDIT,
                "reason": r["transaction__reason"].removeprefix("admin_grant:"), "actor": r["transaction__source_id"].split(":")[0],
                "source": r["transaction__kind"], "date": r["transaction__created_at"]} for r in rows]
    return render(request, "community/manage_grants.html", {"form": form, "selected": selected, "matches": matches, "q": search, "history": history, "available_cb": Decimal(treasury_summary()["available"])/UNITS_PER_CREDIT})
