"""Private organizer income and cancellation controls."""
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST
from .entry_services import cancel_paid_event, settle_entries
from .market_services import is_manager
from .models import TournamentEntryPlan, Wallet
from .services import EconomyError
from .task_views import _pilot_player


def _plans(actor):
    plans = TournamentEntryPlan.objects.select_related("tournament", "beneficiary", "organizer")
    return plans if is_manager(actor.pk) else plans.filter(organizer=actor).filter(
        Q(beneficiary__kind=Wallet.Kind.PLAYER) | Q(mode=TournamentEntryPlan.Mode.GUARANTEE))


@never_cache
@require_GET
def plans(request):
    actor = _pilot_player(request)
    return render(request, "community/entry_plans.html",
                  {"plans": _plans(actor).order_by("-created_at")[:100]})


@never_cache
@csrf_protect
@require_POST
def action(request, plan_id):
    actor = _pilot_player(request)
    plan = get_object_or_404(_plans(actor), pk=plan_id)
    try:
        if request.POST.get("action") == "cancel":
            cancel_paid_event(tournament_id=plan.tournament_id, actor_id=actor.pk)
            messages.success(request, "Cancelled event: entry fees, guarantees and any prize budget returned.")
        elif request.POST.get("action") == "retry":
            result = settle_entries(plan.tournament_id)
            if result and result.status == result.Status.SETTLED:
                messages.success(request, "Participation guarantees resolved." if plan.is_guarantee else "Entry revenue settled.")
            else:
                messages.info(request, "Final sporting evidence is not ready.")
        else:
            raise EconomyError("Unknown entry action")
    except EconomyError as exc:
        messages.error(request, str(exc))
    return redirect("community:entry_plans")
