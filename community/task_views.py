"""Task UI and task-only adapters for PFC's existing Invitation Hub."""
import logging
import uuid
from datetime import datetime, time
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_http_methods

from invites.views import _get_current_player, _push
from .integration import pilot_config, _eligible
from .models import CommunityTask, Wallet
from .services import EconomyError, UNITS_PER_CREDIT
from .task_services import create_task, start_build, respond_invite, transition, current_build, member_ids

logger = logging.getLogger(__name__)
S = CommunityTask.Status


class TaskForm(forms.Form):
    task_id = forms.UUIDField(widget=forms.HiddenInput)
    category = forms.ChoiceField(choices=CommunityTask.Category.choices)
    title = forms.CharField(max_length=100)
    description = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))
    deadline = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    team_size = forms.TypedChoiceField(choices=[(n, str(n)) for n in range(2, 7)], coerce=int, initial=4)
    credits = forms.DecimalField(label="Reward (CB)", min_value=Decimal("0.01"), max_digits=12, decimal_places=3)
    treasury_funded = forms.BooleanField(required=False, label="Use community treasury")

    def __init__(self, *args, **kwargs):
        manager = kwargs.pop("manager", False)
        super().__init__(*args, **kwargs)
        if not manager:
            self.fields.pop("treasury_funded")
        for field in self.fields.values():
            if not field.widget.is_hidden:
                field.widget.attrs["class"] = ("form-select" if isinstance(field.widget, forms.Select)
                    else "form-check-input" if isinstance(field.widget, forms.CheckboxInput)
                    else "form-control")


def _pilot_player(request):
    player = _get_current_player(request)
    if not player or not _eligible(pilot_config(), player.pk, timezone.now()):
        raise Http404
    return player


def task_for_builder(request, player):
    if not player or not _eligible(pilot_config(), player.pk, timezone.now()):
        raise Http404
    try:
        task_id = uuid.UUID(request.GET["task"])
    except (ValueError, KeyError, TypeError):
        raise Http404
    task = get_object_or_404(CommunityTask, pk=task_id, status=S.OPEN, deadline__gt=timezone.now())
    if task.initiator_id == player.pk:
        raise Http404
    return task


@require_http_methods(["GET", "POST"])
def tasks(request):
    player = _pilot_player(request)
    config = pilot_config()
    from .market_services import is_manager
    form = TaskForm(request.POST if request.method == "POST" else None,
                    initial={"task_id": uuid.uuid4()}, manager=is_manager(player.pk))
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            task = create_task(
                actor_id=player.pk, task_id=data["task_id"], title=data["title"],
                description=data["description"], category=data["category"],
                deadline=datetime.combine(data["deadline"], time.max, tzinfo=config[2]),
                team_size=data["team_size"], reward_units=int(data["credits"] * UNITS_PER_CREDIT),
                treasury_funded=data.get("treasury_funded", False),
            )
            return redirect("community:task", task_id=task.pk)
        except (EconomyError, IntegrityError) as exc:
            form.add_error(None, str(exc) if isinstance(exc, EconomyError) else "Task already submitted; refresh the list.")
    wallet = Wallet.objects.filter(player=player).first()
    rows = CommunityTask.objects.select_related("initiator").all()[:100]
    return render(request, "community/tasks.html", {"tasks": rows, "form": form,
        "balance": Decimal(wallet.balance_units) / UNITS_PER_CREDIT if wallet else None})


@require_http_methods(["GET", "POST"])
def task_detail(request, task_id):
    player = _pilot_player(request)
    task = get_object_or_404(CommunityTask.objects.select_related("initiator"), pk=task_id)
    if request.method == "POST":
        try:
            transition(task_id=task.pk, actor_id=player.pk, action=request.POST.get("action"))
        except EconomyError as exc:
            messages.error(request, str(exc))
        return redirect("community:task", task_id=task.pk)
    build = current_build(task)
    members = member_ids(build)
    owner = task.initiator_id == player.pk
    leader = bool(build and build.session.creator_id == player.pk)
    expired = timezone.now() >= task.deadline
    from teams.models import Player
    return render(request, "community/task_detail.html", {
        "task": task, "members": Player.objects.filter(pk__in=members).order_by("name"),
        "can_build": not owner and task.status == S.OPEN and not expired,
        "can_submit": player.pk in members and task.status == S.ASSIGNED and not expired,
        "can_validate": owner and task.status == S.SUBMITTED,
        "can_release": leader and task.status in (S.BUILDING, S.ASSIGNED),
        "can_cancel": owner and (task.status in (S.OPEN, S.BUILDING) or
                                 (expired and task.status == S.ASSIGNED)),
        "deadline_local": task.deadline.astimezone(pilot_config()[2]),
        "reward": Decimal(task.reward_units) / UNITS_PER_CREDIT,
        "bonus": Decimal(task.bonus_bps) / 100,
    })


def _notify(player_id, event_type, payload):
    def send():
        try:
            _push(f"player_{player_id}", event_type, payload)
        except Exception:
            logger.exception("Task invite notification failed")
    transaction.on_commit(send)


@csrf_protect
@require_POST
def send_task_invites(request, sender, data):
    try:
        task_id = uuid.UUID(str(data.get("task_id")))
        raw = data.get("recipient_ids")
        if not isinstance(raw, list) or not 1 <= len(raw) <= 5 or any(type(x) is not int for x in raw):
            raise EconomyError("Select eligible teammates")
        session, invites = start_build(task_id=task_id, actor_id=sender.pk, recipients=raw)
    except (EconomyError, ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    for inv in invites:
        _notify(inv.recipient_id, "invite.received", {
            "invite_id": inv.pk, "token": str(inv.token), "invite_type": inv.invite_type,
            "sender_name": sender.name, "message": inv.message,
            "session_id": session.pk, "target_size": session.target_size,
        })
    return JsonResponse({"ok": True, "invite_type": "team_build",
                         "session_id": session.pk, "session_token": str(session.token),
                         "count": len(invites)})


@csrf_protect
@require_POST
def respond_task_invite(request, token, accept):
    player = _get_current_player(request)
    if not player:
        return JsonResponse({"error": "Not authenticated"}, status=401)
    try:
        task, session, inv = respond_invite(token=token, actor_id=player.pk, accept=accept)
    except EconomyError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    _notify(session.creator_id, "invite.accepted" if accept else "invite.rejected",
            {"invite_id": inv.pk, "token": str(inv.token), "recipient_name": player.name,
             "session_id": session.pk, "target_size": session.target_size,
             "accepted_count": session.accepted_count})
    if task.status == S.ASSIGNED:
        ids = set(session.accepted_players.values_list("pk", flat=True)) | {session.creator_id}
        for pid in ids:
            _notify(pid, "session.ready", {"session_id": session.pk, "task_id": str(task.pk),
                                         "team_name": task.title})
    return JsonResponse({"ok": True, "status": inv.status,
                         "task_ready": task.status == S.ASSIGNED,
                         "task_url": reverse("community:task", args=[task.pk])})
