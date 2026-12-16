"""Task UI and task-only adapters for PFC's existing Invitation Hub."""
import logging
import uuid
from datetime import datetime, time
from decimal import Decimal

from django import forms
from django.utils.translation import gettext as _, gettext_lazy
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
from .task_services import (create_task, start_build, respond_invite, transition, current_build,
                            member_ids, add_task_invites, revoke_task_invite, create_task_with_team)
from invites.models import Invitation
from invites.limits import MAX_GROUP_SIZE, valid_recipient_ids
from teams.models import Player

logger = logging.getLogger(__name__)
S = CommunityTask.Status


class TaskForm(forms.Form):
    task_id = forms.UUIDField(widget=forms.HiddenInput)
    category = forms.ChoiceField(choices=CommunityTask.Category.choices)
    title = forms.CharField(max_length=100)
    description = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))
    deadline = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    team_size = forms.IntegerField(min_value=2, max_value=MAX_GROUP_SIZE, initial=4)
    credits = forms.DecimalField(label=gettext_lazy("Reward (CB)"), min_value=Decimal("0.01"), max_digits=12, decimal_places=3)
    treasury_funded = forms.BooleanField(required=False, label=gettext_lazy("Use community treasury"))
    include_myself = forms.BooleanField(required=False, initial=True, label=gettext_lazy("Include myself"))
    teammates = forms.ModelMultipleChoiceField(
        queryset=Player.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple, label=gettext_lazy("Choose teammates"))

    def __init__(self, *args, **kwargs):
        manager = kwargs.pop("manager", False)
        player_id = kwargs.pop("player_id", None)
        super().__init__(*args, **kwargs)
        self.fields["teammates"].queryset = Player.objects.filter(
            pk__in=pilot_config()[0]).exclude(pk=player_id).order_by("name", "pk")
        if not manager:
            self.fields.pop("treasury_funded")
        for field in self.fields.values():
            if not field.widget.is_hidden and not isinstance(field.widget, forms.CheckboxSelectMultiple):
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
    return task


@require_http_methods(["GET", "POST"])
def tasks(request):
    player = _pilot_player(request)
    config = pilot_config()
    from .market_services import is_manager
    form = TaskForm(request.POST if request.method == "POST" else None,
                    initial={"task_id": uuid.uuid4()}, manager=is_manager(player.pk),
                    player_id=player.pk)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            fields = dict(
                actor_id=player.pk, task_id=data["task_id"], title=data["title"],
                description=data["description"], category=data["category"],
                deadline=datetime.combine(data["deadline"], time.max, tzinfo=config[2]),
                team_size=data["team_size"], reward_units=int(data["credits"] * UNITS_PER_CREDIT),
                treasury_funded=data.get("treasury_funded", False),
            )
            if request.POST.get("creation_mode") == "with_team":
                task, session, invitations = create_task_with_team(
                    recipients=list(data["teammates"].values_list("pk", flat=True)),
                    include_creator=data["include_myself"], **fields)
                if session:
                    _notify_task_invites(player, session, invitations)
            else:
                task = create_task(**fields)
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
            action = request.POST.get("action")
            if action == "invite_more":
                session, invitations = add_task_invites(
                    task_id=task.pk, actor_id=player.pk, recipients=[int(request.POST.get("recipient_id", ""))])
                _notify_task_invites(player, session, invitations)
                messages.success(request, _("Invitation sent."))
            elif action == "revoke_invite":
                revoke_task_invite(task_id=task.pk, actor_id=player.pk,
                                   invitation_id=int(request.POST.get("invitation_id", "")))
                messages.success(request, _("Invitation withdrawn."))
            else:
                transition(task_id=task.pk, actor_id=player.pk, action=action)
        except (EconomyError, ValueError, TypeError) as exc:
            messages.error(request, _(str(exc)) if isinstance(exc, EconomyError) else _("Invalid invitation selection."))
        return redirect("community:task", task_id=task.pk)
    build = current_build(task)
    members = member_ids(build)
    owner = task.initiator_id == player.pk
    leader = bool(build and build.session.creator_id == player.pk)
    expired = timezone.now() >= task.deadline
    from teams.models import Player
    building = bool(build and task.status == S.BUILDING)
    can_manage = building and leader and not expired
    pending = set()
    invitation_rows = []
    candidates = Player.objects.none()
    if building:
        pending = set(build.session.invitations.filter(status=Invitation.STATUS_PENDING)
                      .values_list("recipient_id", flat=True))
    free_places = max(0, task.team_size - len(members | pending)) if building else 0
    if can_manage:
        invitation_rows = build.session.invitations.select_related("recipient").order_by("-created_at")
        if free_places:
            forbidden = members | pending | {build.session.creator_id} | ({task.initiator_id} if task.treasury_funded else set())
            candidates = Player.objects.filter(pk__in=pilot_config()[0]).exclude(
                pk__in=forbidden).order_by("name", "pk")
    return render(request, "community/task_detail.html", {
        "building": building, "team_leader": build.session.creator if building else None,
        "accepted_count": len(members), "pending_count": len(pending),
        "free_places": free_places, "can_manage": can_manage,
        "invitation_rows": invitation_rows, "candidates": candidates,
        "task": task, "members": Player.objects.filter(pk__in=members).order_by("name"),
        "can_build": task.status == S.OPEN and not expired,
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
        if not valid_recipient_ids(raw, maximum=MAX_GROUP_SIZE):
            raise EconomyError("Select eligible teammates")
        session, invites = start_build(task_id=task_id, actor_id=sender.pk, recipients=raw,
                                       include_creator=data.get("include_creator", True))
    except (EconomyError, ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    _notify_task_invites(sender, session, invites)
    return JsonResponse({"ok": True, "invite_type": "team_build",
                         "session_id": session.pk, "session_token": str(session.token),
                         "count": len(invites)})


def _notify_task_invites(sender, session, invites):
    for inv in invites:
        _notify(inv.recipient_id, "invite.received", {
            "invite_id": inv.pk, "token": str(inv.token), "invite_type": inv.invite_type,
            "sender_name": sender.name, "message": inv.message,
            "session_id": session.pk, "target_size": session.target_size,
        })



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
