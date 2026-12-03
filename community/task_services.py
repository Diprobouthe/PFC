"""Task lifecycle, using existing Invitation and TeamBuildSession identities.

Lock order: task -> invitation/build -> ledger issuer. No athletic team mutation.
"""
from django.db import transaction
from django.utils import timezone

from invites.models import Invitation, TeamBuildSession
from teams.models import Player

from .integration import pilot_config, _eligible
from .models import CommunityTask, TaskTeam, TaskAction
from .services import (EconomyError, active_policy, award_reward, reserve_task,
                       settle_task, refund_task)

S = CommunityTask.Status


def require_pilot(player_id):
    config = pilot_config()
    if not _eligible(config, player_id, timezone.now()):
        raise EconomyError("Community pilot unavailable")
    return config


def _log(task, actor_id, action):
    TaskAction.objects.create(task=task, actor_id=actor_id, action=action)


def _task(task_id):
    task = CommunityTask.objects.select_for_update().filter(pk=task_id).first()
    if not task:
        raise EconomyError("Task not found")
    return task


def current_build(task):
    return task.builds.filter(active=True).select_related("session").first()


def member_ids(build):
    if not build:
        return set()
    session = build.session
    return set(session.accepted_players.values_list("pk", flat=True)) | {session.creator_id}


@transaction.atomic
def create_task(*, actor_id, task_id, title, description, category, deadline, team_size, reward_units,
                treasury_funded=False):
    require_pilot(actor_id)
    if treasury_funded:
        from .market_services import require_manager
        require_manager(actor_id)
    prior = CommunityTask.objects.select_for_update().filter(pk=task_id).first()
    if prior:
        if (prior.initiator_id, prior.title, prior.description, prior.category,
            prior.deadline, prior.team_size, prior.reward_units, prior.treasury_funded) != (
            actor_id, title, description, category, deadline, team_size, reward_units, treasury_funded):
            raise EconomyError("Task identifier already used")
        return prior
    if not title or not description or category not in CommunityTask.Category.values:
        raise EconomyError("Task title, description and category required")
    if not 2 <= team_size <= 6 or reward_units < max(6, team_size) or deadline <= timezone.now():
        raise EconomyError("Invalid budget, team size or deadline")
    policy = active_policy()
    if not treasury_funded:
        award_reward(player_id=actor_id, reward="initial", source_type="player", source_id=actor_id)
    task = CommunityTask.objects.create(
        id=task_id, initiator_id=actor_id, title=title, description=description,
        category=category, deadline=deadline, team_size=team_size, reward_units=reward_units,
        policy=policy, bonus_bps=0 if treasury_funded else policy.task_initiator_bps,
        treasury_funded=treasury_funded,
    )
    reserve_task(task_id=task.pk, player_id=actor_id, units=reward_units,
                 treasury_funded=treasury_funded)
    _log(task, actor_id, "created")
    return task


@transaction.atomic
def start_build(*, task_id, actor_id, recipients):
    config = require_pilot(actor_id)
    task = _task(task_id)
    ids = set(recipients)
    if task.status != S.OPEN or timezone.now() >= task.deadline:
        raise EconomyError("Task is not open")
    if actor_id == task.initiator_id or task.initiator_id in ids or actor_id in ids:
        raise EconomyError("Task initiator validates and cannot join the execution team")
    if len(ids) != task.team_size - 1 or not ids <= config[0]:
        raise EconomyError("Select exactly the required number of eligible teammates")
    if set(Player.objects.filter(pk__in=ids).values_list("pk", flat=True)) != ids:
        raise EconomyError("Unknown teammate")
    session = TeamBuildSession.objects.create(
        creator_id=actor_id, build_type=TeamBuildSession.BUILD_TYPE_TASK,
        target_size=task.team_size, include_creator=True,
        proposed_team_name=task.title,
    )
    TaskTeam.objects.create(task=task, session=session)
    invites = [Invitation.objects.create(
        invite_type=Invitation.INVITE_TYPE_TEAM, sender_id=actor_id,
        recipient_id=pid, session=session, message=f"Community Task: {task.title}"[:200],
        expires_at=task.deadline,
    ) for pid in sorted(ids)]
    task.status = S.BUILDING
    task.save(update_fields=["status"])
    _log(task, actor_id, "build_started")
    return session, invites


def _release(task, build):
    if build:
        session = build.session
        session.status = TeamBuildSession.SESSION_CANCELLED
        session.save(update_fields=["status"])
        session.invitations.filter(status=Invitation.STATUS_PENDING).update(
            status=Invitation.STATUS_EXPIRED, responded_at=timezone.now())
        build.active = False
        build.save(update_fields=["active"])


@transaction.atomic
def respond_invite(*, token, actor_id, accept):
    require_pilot(actor_id)
    link = TaskTeam.objects.filter(session__invitations__token=token).first()
    if not link:
        raise EconomyError("Task invite not found")
    task = _task(link.task_id)
    build = current_build(task)
    if not build or build.pk != link.pk or task.status != S.BUILDING:
        raise EconomyError("Task team is no longer being formed")
    session = TeamBuildSession.objects.select_for_update().get(pk=build.session_id)
    inv = Invitation.objects.select_for_update().get(token=token, session=session)
    if inv.recipient_id != actor_id or not inv.is_pending or timezone.now() >= task.deadline:
        raise EconomyError("Invitation is not available")
    if accept:
        inv.accept()
        session.accepted_players.add(actor_id)
        _log(task, actor_id, "invite_accepted")
        if session.is_ready:
            session.status = TeamBuildSession.SESSION_COMPLETE
            session.completed_at = timezone.now()
            session.save(update_fields=["status", "completed_at"])
            task.status = S.ASSIGNED
            task.save(update_fields=["status"])
            _log(task, actor_id, "team_ready")
    else:
        inv.reject()
        _release(task, build)
        task.status = S.OPEN
        task.save(update_fields=["status"])
        _log(task, actor_id, "invite_declined")
    return task, session, inv


@transaction.atomic
def transition(*, task_id, actor_id, action):
    config = require_pilot(actor_id)
    task = _task(task_id)
    build = current_build(task)
    members = member_ids(build)
    owner = actor_id == task.initiator_id
    leader = bool(build and actor_id == build.session.creator_id)
    expired = timezone.now() >= task.deadline
    if action == "submit" and task.status == S.ASSIGNED and actor_id in members and not expired:
        task.status = S.SUBMITTED
    elif action == "agree" and task.status == S.SUBMITTED and owner:
        if not members or len(members) != task.team_size or not members <= config[0]:
            raise EconomyError("Task roster is no longer eligible")
        quotient, remainder = divmod(task.reward_units, len(members))
        allocations = {pid: quotient + (i < remainder) for i, pid in enumerate(sorted(members))}
        for pid in sorted(members):
            award_reward(player_id=pid, reward="initial", source_type="player", source_id=pid)
        settle_task(task_id=task.pk, recipient_units=allocations,
                    bonus_bps=task.bonus_bps, policy=task.policy)
        task.status = S.COMPLETED
    elif action == "disagree" and task.status == S.SUBMITTED and owner:
        task.status = S.ASSIGNED
    elif action == "release" and task.status in (S.BUILDING, S.ASSIGNED) and leader:
        _release(task, build)
        task.status = S.OPEN
    elif action == "cancel" and owner and (
            task.status in (S.OPEN, S.BUILDING) or (expired and task.status == S.ASSIGNED)):
        refund_task(task_id=task.pk)
        _release(task, build)
        task.status = S.CANCELLED
    else:
        raise EconomyError("Action not allowed in current task state")
    task.save(update_fields=["status"])
    _log(task, actor_id, action)
    return task
