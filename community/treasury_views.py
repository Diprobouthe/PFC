"""Member-facing treasury and explicit, CSRF-protected contributions."""
import uuid
from decimal import Decimal
from django import forms
from django.utils.translation import gettext as _, gettext_lazy
from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST
from .task_views import _pilot_player
from .services import EconomyError, UNITS_PER_CREDIT
from .treasury_services import contribute_player, treasury_context, treasury_history


class ContributionForm(forms.Form):
    contribution_id = forms.UUIDField(widget=forms.HiddenInput)
    amount = forms.DecimalField(min_value=Decimal("0.001"), max_digits=12, decimal_places=3)

    def units(self):
        return int(self.cleaned_data["amount"] * UNITS_PER_CREDIT)


def contribution_context():
    return {"treasury": treasury_context(), "contribution_id": uuid.uuid4()}


@never_cache
@require_GET
def treasury(request):
    _pilot_player(request)
    return render(request, "community/treasury.html",
                  {**contribution_context(), "history": treasury_history()})


@never_cache
@csrf_protect
@require_POST
def contribute(request):
    player = _pilot_player(request)
    form = ContributionForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Enter a valid CB contribution."))
    else:
        try:
            contribute_player(player_id=player.pk,
                              contribution_id=form.cleaned_data["contribution_id"],
                              units=form.units())
            messages.success(request, _("Community contribution recorded."))
        except EconomyError as exc:
            messages.error(request, _(str(exc)))
    return redirect("community:treasury")
