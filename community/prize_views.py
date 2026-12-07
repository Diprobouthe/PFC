"""Authorized funding oversight; no sports-result or wallet editing."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST
from .task_views import _pilot_player
from .market_services import is_manager
from .models import TournamentPrizePlan, Wallet
from .prize_services import cancel_prize, settle_prize
from .services import EconomyError


def _plans(actor):
    plans = TournamentPrizePlan.objects.select_related("tournament", "payer", "organizer")
    if not is_manager(actor.pk):
        plans = plans.filter(organizer=actor, payer__kind=Wallet.Kind.PLAYER)
    return plans


@never_cache
@require_GET
def plans(request):
    actor = _pilot_player(request)
    return render(request, "community/prize_plans.html",
                  {"plans": _plans(actor).order_by("-created_at")[:100]})


@never_cache
@csrf_protect
@require_POST
def action(request, plan_id):
    actor = _pilot_player(request)
    plan = get_object_or_404(_plans(actor), pk=plan_id)
    try:
        if request.POST.get("action") == "cancel":
            from .entry_services import entry_plan, cancel_paid_event
            if entry_plan(plan.tournament):
                cancel_paid_event(tournament_id=plan.tournament_id, actor_id=actor.pk)
            else:
                cancel_prize(tournament_id=plan.tournament_id, actor_id=actor.pk)
            messages.success(request, "Prize budget released.")
        elif request.POST.get("action") == "retry":
            result = settle_prize(plan.tournament_id)
            if result and result.status == TournamentPrizePlan.Status.SETTLED:
                messages.success(request, "Prize settlement completed.")
            else:
                messages.info(request, "The final tournament result is not ready for settlement.")
        else:
            raise EconomyError("Unknown funding action")
    except EconomyError as exc:
        messages.error(request, str(exc))
    return redirect("community:prize_plans")
