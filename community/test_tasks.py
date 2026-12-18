import uuid
from datetime import timedelta
from decimal import Decimal

from django.test import Client, TestCase, override_settings
from django.utils import timezone
from django.urls import reverse

from billboard.community_presence import CommunityPresenceReport
from courts.models import CourtComplex
from friendly_games.models import PlayerCodename
from invites.models import TeamBuildSession, Invitation
from teams.models import Team
from .crowd_rewards import record_report, process_crowd_report
from .models import CommunityTask, CrowdReportEvent, LedgerTransaction, TaskAction, Wallet
from .services import EconomyError, InsufficientFunds
from .task_services import (create_task, start_build, respond_invite, transition,
                            add_task_invites, revoke_task_invite, expire_idle_builds)
from .tests import make_players


class TaskTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = make_players()
        self.ca, self.cb, self.cc = [
            PlayerCodename.objects.get_or_create(player=p)[0].codename
            for p in (self.a, self.b, self.c)]
        self.config = override_settings(
            COMMUNITY_ECONOMY_ENABLED=True,
            COMMUNITY_PILOT_PLAYER_IDS=",".join(str(p.pk) for p in (self.a, self.b, self.c)),
            COMMUNITY_PILOT_START=(timezone.now()-timedelta(days=1)).isoformat(),
            COMMUNITY_PILOT_TIMEZONE="Europe/Athens",
        )
        self.config.enable()
        self.addCleanup(self.config.disable)
        self.deadline = timezone.now() + timedelta(days=2)

    def create(self, **kw):
        fields = dict(actor_id=self.a.pk, task_id=uuid.uuid4(), title="Court gravel",
                      description="Restore court", category="maintenance",
                      deadline=self.deadline, team_size=2, reward_units=50001)
        fields.update(kw)
        return create_task(**fields)

    def build(self, task):
        s, invites = start_build(task_id=task.pk, actor_id=self.b.pk, recipients=[self.c.pk])
        return s, invites[0]

    def ready(self):
        task = self.create()
        s, inv = self.build(task)
        respond_invite(token=inv.token, actor_id=self.c.pk, accept=True)
        return task, s

    def balance(self, p):
        return Wallet.objects.get(player=p).balance_units

    def test_eight_person_task_build_and_settlement(self):
        from teams.models import Player
        extra = [Player.objects.create(name=f"Task member {i}", team=self.a.team) for i in range(6)]
        members = [self.b, self.c] + extra
        ids = ",".join(str(p.pk) for p in [self.a] + members)
        with override_settings(COMMUNITY_PILOT_PLAYER_IDS=ids):
            task = self.create(team_size=8)
            session, invitations = start_build(task_id=task.pk, actor_id=self.b.pk,
                recipients=[p.pk for p in members if p.pk != self.b.pk])
            self.assertEqual(len(invitations), 7)
            for inv in invitations:
                respond_invite(token=inv.token, actor_id=inv.recipient_id, accept=True)
            task.refresh_from_db()
            self.assertEqual(task.status, "assigned")
            transition(task_id=task.pk, actor_id=self.b.pk, action="submit")
            transition(task_id=task.pk, actor_id=self.a.pk, action="agree")
            task.refresh_from_db()
            self.assertEqual(task.status, "completed")
            self.assertEqual(Wallet.objects.get(key=f"escrow:{task.pk}").balance_units, 0)
            self.assertEqual(LedgerTransaction.objects.filter(kind="settle").count(), 1)
            with self.assertRaises(EconomyError):
                self.create(team_size=21)

    def test_create_reserve_and_duplicate(self):
        pk = uuid.uuid4()
        t = self.create(task_id=pk)
        self.assertEqual(self.create(task_id=pk).pk, t.pk)
        self.assertEqual(self.balance(self.a), 49999)
        self.assertEqual(CommunityTask.objects.count(), 1)
        with self.assertRaises(InsufficientFunds):
            self.create(reward_units=60000)
        self.assertEqual(CommunityTask.objects.count(), 1)

    def test_task_team_no_sport_mutation_and_settlement(self):
        teams_before = Team.objects.count()
        original_team = self.b.team_id
        task, session = self.ready()
        session.refresh_from_db()
        self.assertEqual(session.status, TeamBuildSession.SESSION_COMPLETE)
        self.assertIsNone(session.created_team_id)
        self.assertIsNone(session.create_team())
        self.b.refresh_from_db()
        self.c.refresh_from_db()
        self.assertEqual(self.b.team_id, original_team)
        self.assertEqual(self.c.team_id, original_team)
        self.assertEqual(Team.objects.count(), teams_before)
        transition(task_id=task.pk, actor_id=self.b.pk, action="submit")
        with self.assertRaises(EconomyError):
            transition(task_id=task.pk, actor_id=self.b.pk, action="agree")
        transition(task_id=task.pk, actor_id=self.a.pk, action="agree")
        self.assertEqual(self.balance(self.a), 49999)
        self.assertEqual(Wallet.objects.get(key="treasury:pilot").balance_units, 5000)
        self.assertEqual(self.balance(self.b)+self.balance(self.c), 250001)
        self.assertEqual(Wallet.objects.get(key=f"escrow:{task.pk}").balance_units, 0)
        with self.assertRaises(EconomyError):
            transition(task_id=task.pk, actor_id=self.a.pk, action="agree")
        self.assertEqual(LedgerTransaction.objects.filter(kind="settle").count(), 1)

    def test_reject_result_and_resubmit(self):
        task, _ = self.ready()
        transition(task_id=task.pk, actor_id=self.c.pk, action="submit")
        transition(task_id=task.pk, actor_id=self.a.pk, action="disagree")
        self.assertFalse(LedgerTransaction.objects.filter(kind="settle").exists())
        transition(task_id=task.pk, actor_id=self.b.pk, action="submit")
        transition(task_id=task.pk, actor_id=self.a.pk, action="agree")
        self.assertEqual(list(TaskAction.objects.filter(task=task).values_list("action", flat=True))[-4:],
                         ["submit", "disagree", "submit", "agree"])

    def test_decline_keeps_team_and_stale_invitation_cannot_accept(self):
        task = self.create()
        session, inv = self.build(task)
        respond_invite(token=inv.token, actor_id=self.c.pk, accept=False)
        task.refresh_from_db()
        self.assertEqual(task.status, "building")
        self.assertEqual(session.accepted_count, 1)
        _, new = add_task_invites(task_id=task.pk, actor_id=self.b.pk, recipients=[self.c.pk])
        with self.assertRaises(EconomyError):
            respond_invite(token=inv.token, actor_id=self.c.pk, accept=True)
        respond_invite(token=new[0].token, actor_id=self.c.pk, accept=True)
        task.refresh_from_db()
        self.assertEqual(task.status, "assigned")

    def test_replace_pending_preserves_accepted_and_escrow(self):
        from teams.models import Player
        d = Player.objects.create(name="Replacement D", team=self.a.team)
        e = Player.objects.create(name="Replacement E", team=self.a.team)
        ids = ",".join(str(p.pk) for p in (self.a, self.b, self.c, d, e))
        with override_settings(COMMUNITY_PILOT_PLAYER_IDS=ids):
            task = self.create(team_size=3)
            session, invitations = start_build(task_id=task.pk, actor_id=self.b.pk, recipients=[self.c.pk, d.pk])
            by_player = {inv.recipient_id: inv for inv in invitations}
            respond_invite(token=by_player[self.c.pk].token, actor_id=self.c.pk, accept=True)
            with self.assertRaises(EconomyError):
                add_task_invites(task_id=task.pk, actor_id=self.b.pk, recipients=[e.pk])
            with self.assertRaises(EconomyError):
                revoke_task_invite(task_id=task.pk, actor_id=self.c.pk, invitation_id=by_player[d.pk].pk)
            with self.assertRaises(EconomyError):
                revoke_task_invite(task_id=task.pk, actor_id=self.b.pk, invitation_id=by_player[self.c.pk].pk)
            revoke_task_invite(task_id=task.pk, actor_id=self.b.pk, invitation_id=by_player[d.pk].pk)
            self.assertEqual(session.accepted_count, 2)
            self.login(self.cb)
            page = self.client.get(reverse("community:task", args=[task.pk]))
            self.assertContains(page, "Manage Task Team")
            self.assertContains(page, "Replacement E")
            response = self.client.post(reverse("community:task", args=[task.pk]),
                                        {"action":"invite_more", "recipient_id":e.pk})
            self.assertEqual(response.status_code, 302)
            inv = session.invitations.get(recipient=e)
            with self.assertRaises(EconomyError):
                respond_invite(token=by_player[d.pk].token, actor_id=d.pk, accept=True)
            respond_invite(token=inv.token, actor_id=e.pk, accept=True)
            task.refresh_from_db()
            self.assertEqual(task.status, "assigned")
            self.assertEqual(session.accepted_count, 3)
            self.assertEqual(Wallet.objects.get(key=f"escrow:{task.pk}").balance_units, 50001)

    def test_idle_build_releases_without_refunding_task(self):
        from .models import TaskTeam
        task = self.create()
        session, inv = self.build(task)
        self.assertEqual(expire_idle_builds(), 0)
        past = timezone.now() - timedelta(hours=25)
        TaskAction.objects.filter(task=task).update(created_at=past)
        TaskTeam.objects.filter(task=task).update(created_at=past)
        self.assertEqual(expire_idle_builds(), 1)
        task.refresh_from_db()
        inv.refresh_from_db()
        self.assertEqual(task.status, "open")
        self.assertEqual(inv.status, Invitation.STATUS_EXPIRED)
        self.assertEqual(Wallet.objects.get(key=f"escrow:{task.pk}").balance_units, 50001)
        self.build(task)

    def test_cancel_refunds_and_closes_invites(self):
        task = self.create()
        _, inv = self.build(task)
        transition(task_id=task.pk, actor_id=self.a.pk, action="cancel")
        self.assertEqual(self.balance(self.a), 100000)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invitation.STATUS_EXPIRED)

    def test_wrong_recipient_cannot_accept(self):
        task = self.create()
        _, inv = self.build(task)
        with self.assertRaises(EconomyError):
            respond_invite(token=inv.token, actor_id=self.a.pk, accept=True)

    def test_personal_owner_can_lead_and_receive_worker_share_only(self):
        task = self.create(reward_units=60000)
        session, invites = start_build(task_id=task.pk, actor_id=self.a.pk, recipients=[self.b.pk])
        respond_invite(token=invites[0].token, actor_id=self.b.pk, accept=True)
        transition(task_id=task.pk, actor_id=self.a.pk, action="submit")
        transition(task_id=task.pk, actor_id=self.a.pk, action="agree")
        self.assertEqual(self.balance(self.a), 70000)
        self.assertEqual(Wallet.objects.get(key="treasury:pilot").balance_units, 6000)
        self.assertEqual(self.balance(self.b), 130000)
        self.assertEqual(Wallet.objects.get(key=f"escrow:{task.pk}").balance_units, 0)
        self.assertEqual(session.accepted_count, 2)

    def test_personal_owner_can_be_invited_by_another_leader(self):
        task = self.create()
        session, invites = start_build(task_id=task.pk, actor_id=self.b.pk, recipients=[self.a.pk])
        respond_invite(token=invites[0].token, actor_id=self.a.pk, accept=True)
        task.refresh_from_db()
        self.assertEqual(task.status, "assigned")
        self.assertEqual(session.accepted_count, 2)

    def test_create_and_invite_atomic_and_replay_safe(self):
        self.login(self.ca)
        task_id = uuid.uuid4()
        data = {"task_id": str(task_id), "title":"New task", "description":"Help",
                "category":"maintenance", "deadline":self.deadline.date().isoformat(),
                "team_size":2, "credits":"50", "creation_mode":"with_team",
                "teammates":[self.b.pk,self.c.pk], "include_myself":"on"}
        url = reverse("community:tasks")
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(CommunityTask.objects.filter(pk=task_id).exists())
        self.assertFalse(Wallet.objects.filter(player=self.a).exists())
        data["teammates"] = [self.b.pk]
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        task = CommunityTask.objects.get(pk=task_id)
        self.assertEqual(task.status, "building")
        self.assertEqual(task.builds.count(), 1)
        self.assertEqual(self.balance(self.a), 50000)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(task.builds.count(), 1)
        self.assertEqual(Invitation.objects.filter(session__community_task_team__task=task).count(), 1)
        self.assertEqual(self.balance(self.a), 50000)
        transition(task_id=task.pk, actor_id=self.a.pk, action="release")
        self.assertEqual(self.client.post(url, data).status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, "open")
        self.assertEqual(task.builds.count(), 1)
        self.assertContains(self.client.get(reverse("community:task", args=[task.pk])), "Create Team for Task")
        self.assertEqual(self.client.get(reverse("invites:hub"), {"task":str(task.pk)}).status_code, 200)

    def test_organizer_not_included_can_invite_full_team_and_generate_dividend(self):
        self.login(self.ca)
        task_id = uuid.uuid4()
        data = {"task_id": str(task_id), "title":"Organize only", "description":"Help",
                "category":"maintenance", "deadline":self.deadline.date().isoformat(),
                "team_size":2, "credits":"50", "creation_mode":"with_team",
                "teammates":[self.b.pk,self.c.pk]}
        self.assertEqual(self.client.post(reverse("community:tasks"), data).status_code, 302)
        task = CommunityTask.objects.get(pk=task_id)
        session = task.builds.get().session
        self.assertFalse(session.include_creator)
        self.assertEqual(session.accepted_count, 0)
        invs = list(session.invitations.all())
        for inv in invs:
            respond_invite(token=inv.token, actor_id=inv.recipient_id, accept=True)
        task.refresh_from_db()
        self.assertEqual(task.status, "assigned")
        self.assertEqual(session.accepted_count, 2)
        with self.assertRaises(EconomyError):
            transition(task_id=task.pk, actor_id=self.a.pk, action="submit")
        transition(task_id=task.pk, actor_id=self.b.pk, action="submit")
        transition(task_id=task.pk, actor_id=self.a.pk, action="agree")
        self.assertEqual(self.balance(self.a), 50000)
        self.assertEqual(Wallet.objects.get(key="treasury:pilot").balance_units, 5000)
        self.assertEqual(self.balance(self.b), 125000)
        self.assertEqual(self.balance(self.c), 125000)

    def test_nonparticipant_leader_can_replace_without_counting_as_member(self):
        task = self.create()
        session, invites = start_build(task_id=task.pk, actor_id=self.a.pk,
                                       recipients=[self.b.pk,self.c.pk], include_creator=False)
        inv = next(i for i in invites if i.recipient_id == self.c.pk)
        revoke_task_invite(task_id=task.pk, actor_id=self.a.pk, invitation_id=inv.pk)
        with self.assertRaises(EconomyError):
            add_task_invites(task_id=task.pk, actor_id=self.a.pk, recipients=[self.a.pk])
        _, new = add_task_invites(task_id=task.pk, actor_id=self.a.pk, recipients=[self.c.pk])
        respond_invite(token=new[0].token, actor_id=self.c.pk, accept=True)
        other = next(i for i in invites if i.recipient_id == self.b.pk)
        respond_invite(token=other.token, actor_id=self.b.pk, accept=True)
        self.assertEqual(session.accepted_count, 2)
        task.refresh_from_db()
        self.assertEqual(task.status, "assigned")

    def test_creation_search_and_include_controls(self):
        self.login(self.ca)
        r = self.client.get(reverse("community:tasks"))
        self.assertContains(r, 'id="task-player-search"')
        self.assertContains(r, "Include myself")

    def test_create_only_keeps_task_open(self):
        self.login(self.ca)
        task_id = uuid.uuid4()
        r = self.client.post(reverse("community:tasks"), {
            "task_id": str(task_id), "title":"Open task", "description":"Help",
            "category":"maintenance", "deadline":self.deadline.date().isoformat(),
            "team_size":2, "credits":"50", "creation_mode":"open"})
        self.assertEqual(r.status_code, 302)
        task = CommunityTask.objects.get(pk=task_id)
        self.assertEqual(task.status, "open")
        self.assertFalse(task.builds.exists())

    def login(self, code):
        session = self.client.session
        session["player_codename"] = code
        session.save()

    def test_existing_invitation_hub_and_accept_route(self):
        task = self.create()
        self.login(self.cb)
        r = self.client.get(reverse("invites:hub"), {"task": str(task.pk)})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Create Team for Task")
        r = self.client.post(reverse("invites:send"), data={
            "invite_type": "team_build", "build_type": "task", "task_id": str(task.pk),
            "target_size": 2, "recipient_ids": [self.c.pk]}, content_type="application/json")
        self.assertTrue(r.json()["ok"], r.content)
        inv = Invitation.objects.get(session_id=r.json()["session_id"])
        self.login(self.cc)
        r = self.client.post(reverse("invites:accept", args=[inv.token]))
        self.assertTrue(r.json()["task_ready"], r.content)
        r = self.client.get(reverse("community:task", args=[task.pk]))
        self.assertContains(r, "Submit Result")

    def test_task_invitation_requires_csrf_even_on_legacy_route(self):
        client = Client(enforce_csrf_checks=True)
        session = client.session
        session["player_codename"] = self.cb
        session.save()
        task = self.create()
        response = client.post(reverse("invites:send"), data={
            "invite_type": "team_build", "build_type": "task", "task_id": str(task.pk),
            "target_size": 2, "recipient_ids": [self.c.pk]}, content_type="application/json")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(task.builds.exists())

    def test_disabled_has_no_task_ui(self):
        self.login(self.ca)
        with override_settings(COMMUNITY_ECONOMY_ENABLED=False):
            self.assertEqual(self.client.get(reverse("community:tasks")).status_code, 404)
            with self.assertRaises(EconomyError):
                self.create()

    def test_crowd_reports_repeated_updates_and_source_history(self):
        court = CourtComplex.objects.create(name="Pilot")
        report = CommunityPresenceReport.create_or_update(court, 6, self.ca)
        with self.captureOnCommitCallbacks(execute=True):
            record_report(report, self.ca, 6)
        first = CrowdReportEvent.objects.get()
        self.assertTrue(first.rewarded)
        report.update_count(7, self.ca)
        with self.captureOnCommitCallbacks(execute=True):
            record_report(report, self.ca, 7)
        self.assertEqual(self.balance(self.a), 100500)
        self.assertEqual(set(CrowdReportEvent.objects.values_list("reported_count", flat=True)), {6, 7})
        CrowdReportEvent.objects.filter(pk=first.pk).update(created_at=timezone.now()-timedelta(minutes=16))
        with self.captureOnCommitCallbacks(execute=True):
            record_report(report, self.ca, 7)
        self.assertEqual(self.balance(self.a), 101000)
        process_crowd_report(first.pk)
        self.assertEqual(self.balance(self.a), 101000)

    def test_crowd_cap_four_per_pilot_day(self):
        from datetime import datetime, time
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("Europe/Athens")
        day = timezone.now().astimezone(zone).date() - timedelta(days=1)
        noon = datetime.combine(day, time(12), tzinfo=zone)
        with override_settings(COMMUNITY_PILOT_START=(noon-timedelta(days=1)).isoformat()):
            for i in range(5):
                row = CrowdReportEvent.objects.create(player=self.a, court_id_snapshot=1,
                    report_id_snapshot=1, reported_count=6+i)
                CrowdReportEvent.objects.filter(pk=row.pk).update(
                    created_at=noon+timedelta(minutes=16*i))
                process_crowd_report(row.pk)
            self.assertEqual(self.balance(self.a), 102000)
            self.assertEqual(CrowdReportEvent.objects.filter(rewarded=True).count(), 4)
            self.assertEqual(CrowdReportEvent.objects.count(), 5)
            row = CrowdReportEvent.objects.create(player=self.a, court_id_snapshot=1,
                report_id_snapshot=1, reported_count=7)
            CrowdReportEvent.objects.filter(pk=row.pk).update(
                created_at=noon+timedelta(hours=12))
            process_crowd_report(row.pk)
            self.assertEqual(self.balance(self.a), 102500)
