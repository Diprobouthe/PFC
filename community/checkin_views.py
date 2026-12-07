"""Private attendance pages; all mutations require POST, identity and CSRF."""
from django.contrib import messages
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from invites.views import _get_current_player
from tournaments.models import Tournament, MeleePlayer
from .models import TournamentCheckIn, TournamentCheckInRecord
from .checkin_services import request_checkin, roster, mark_registration, self_checkin, physical_venue, minimum_confirmed, PRESENT, S
from .services import EconomyError


def _manager(request, tournament):
    from pfc_core.simple_creator import _has_simple_tournament_management_access
    if not _has_simple_tournament_management_access(request, tournament):
        raise Http404


@never_cache
@csrf_protect
@require_POST
def open_checkin(request, tournament_id):
    t = get_object_or_404(Tournament, pk=tournament_id)
    _manager(request, t)
    try:
        request_checkin(t.pk)
    except EconomyError as exc:
        messages.error(request, str(exc))
        return redirect("manage_tournament", tournament_id=t.pk)
    return redirect("tournament_checkin_manage", tournament_id=t.pk)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def manage(request, tournament_id):
    t = get_object_or_404(Tournament, pk=tournament_id)
    _manager(request, t)
    checkin = get_object_or_404(TournamentCheckIn, tournament=t)
    if request.method == "POST":
        actor = _get_current_player(request)
        try:
            registration_id = int(request.POST.get("registration_id", ""))
            mark_registration(tournament_id=t.pk, registration_id=registration_id,
                status=request.POST.get("status"), operator_player_id=actor.pk if actor else None,
                operator_user_id=request.user.pk if request.user.is_authenticated else None)
        except (EconomyError, ValueError) as exc:
            messages.error(request, str(exc))
        return redirect("tournament_checkin_manage", tournament_id=t.pk)
    rows = roster(checkin)
    signature = ','.join(f'{row["registration"].pk}:{row["status"]}' for row in rows)
    if request.GET.get('state') == '1':
        return JsonResponse({'signature': signature, 'closed': bool(checkin.closed_at)})
    if checkin.closed_at:
        # After the draw, the actual roster no longer contains absent players.
        records = checkin.records.filter(status=S.ABSENT).select_related("player")
    else:
        records = []
    return render(request, "community/checkin_manage.html", {
        "tournament": t, "checkin": checkin, "rows": rows, "absent_records": records,
        "signature": signature,
        "minimum_confirmed": minimum_confirmed(t),
        "present_count": sum(row["status"] in PRESENT for row in rows),
        "pending_count": sum(row["status"] == S.PENDING for row in rows),
        "absent_count": sum(row["status"] == S.ABSENT for row in rows),
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def player_checkin(request, tournament_id):
    t = get_object_or_404(Tournament, pk=tournament_id)
    player = _get_current_player(request)
    if player is None:
        return render(request, "community/checkin_player.html", {"tournament": t, "login_required": True}, status=403)
    checkin = get_object_or_404(TournamentCheckIn, tournament=t)
    reg = get_object_or_404(MeleePlayer, tournament=t, player=player)
    if request.method == "POST":
        try:
            self_checkin(tournament_id=t.pk, player_id=player.pk,
                         method=request.POST.get("method"), location=request.POST)
            messages.success(request, "Your tournament attendance was recorded.")
        except EconomyError as exc:
            messages.error(request, str(exc))
        return redirect("tournament_checkin_player", tournament_id=t.pk)
    record = checkin.records.filter(registration_id_snapshot=reg.pk, player=player).first()
    return render(request, "community/checkin_player.html", {
        "tournament": t, "checkin": checkin, "record": record,
        "gps_available": physical_venue(t) is not None,
        "closed": bool(checkin.closed_at or t.melee_teams_generated or not t.is_active or t.is_archived),
    })


@never_cache
@require_GET
def pending(request):
    """Durable fallback for an open/resumed app, without new polling workers."""
    player = _get_current_player(request)
    if not player:
        return JsonResponse({"pending": []})
    confirmed = TournamentCheckInRecord.objects.filter(
        checkin__tournament_id=OuterRef("tournament_id"), registration_id_snapshot=OuterRef("pk"),
        player_id=player.pk).exclude(status=S.PENDING)
    regs = MeleePlayer.objects.filter(player=player,
        tournament__attendance_checkin__isnull=False,
        tournament__attendance_checkin__closed_at__isnull=True,
        tournament__is_active=True, tournament__is_archived=False,
        tournament__melee_teams_generated=False).annotate(done=Exists(confirmed)).filter(done=False)
    return JsonResponse({"pending": [
        {"id": reg.tournament_id, "name": reg.tournament.name,
         "url": reverse("tournament_checkin_player", args=[reg.tournament_id])}
        for reg in regs.select_related("tournament").order_by("tournament__start_date")[:5]
    ]})
