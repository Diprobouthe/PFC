import json
from unittest.mock import patch

from django.test import Client, TestCase
from django.urls import reverse

from friendly_games.models import PlayerCodename
from invites.models import Invitation, TeamBuildSession
from teams.models import Player, Team


class LightweightMessageTests(TestCase):
    def setUp(self):
        team = Team.objects.create(name="Message fixture team")
        self.sender = Player.objects.create(name="Sender", team=team)
        self.recipient = Player.objects.create(name="Recipient", team=team)
        self.other = Player.objects.create(name="Other", team=team)
        self.codes = {}
        for p, code in ((self.sender, "MSG001"), (self.recipient, "MSG002"), (self.other, "MSG003")):
            PlayerCodename.objects.create(player=p, codename=code)
            self.codes[p.pk] = code

    def sign_in(self, player, client=None):
        client = client or self.client
        session = client.session
        session["player_codename"] = self.codes[player.pk]
        session["session_active"] = True
        session.save()
        return client

    def send(self, **overrides):
        data = {"invite_type": "message", "recipient_ids": [self.recipient.pk],
                "message": "Hello"}
        data.update(overrides)
        return self.client.post(reverse("invites:send"), json.dumps(data), content_type="application/json")

    @patch("invites.views._push")
    def test_existing_transport_read_and_reply_without_team_side_effects(self, push):
        self.sign_in(self.sender)
        result = self.send(recipient_ids=[self.recipient.pk, self.recipient.pk, self.sender.pk])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["count"], 1)
        self.assertEqual(result.json()["messages"][0]["message"], "Hello")
        self.assertTrue(result.json()["messages"][0]["outgoing"])
        inv = Invitation.objects.get()
        self.assertEqual(inv.invite_type, Invitation.INVITE_TYPE_MESSAGE)
        self.assertIsNone(inv.session_id)
        push.assert_called_once()
        self.assertEqual(push.call_args.args[0], f"player_{self.recipient.pk}")
        self.assertEqual(push.call_args.args[1], "invite.received")
        self.assertEqual(push.call_args.args[2]["invite_type"], "message")
        self.sign_in(self.other)
        self.assertEqual(self.client.post(reverse("invites:read", args=[inv.token])).status_code, 404)
        self.sign_in(self.recipient)
        inbox = self.client.get(reverse("invites:inbox")).json()["invites"]
        self.assertEqual(inbox[0]["sender_id"], self.sender.pk)
        for action in ("accept", "reject"):
            self.assertEqual(self.client.post(reverse("invites:"+action, args=[inv.token])).status_code, 400)
        for _ in range(2):
            self.assertEqual(self.client.post(reverse("invites:read", args=[inv.token])).status_code, 200)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invitation.STATUS_READ)
        self.assertIsNotNone(inv.responded_at)
        self.assertEqual(self.client.get(reverse("invites:inbox")).json()["invites"], [])
        history = self.client.get(reverse("invites:accepted_history")).json()["invitations"]
        self.assertEqual(history[0]["status"], "read")
        self.assertEqual(history[0]["sender_id"], self.sender.pk)
        self.assertEqual(self.send(recipient_ids=[self.sender.pk], message="Reply").status_code, 200)
        self.assertEqual(TeamBuildSession.objects.count(), 0)
        self.assertEqual(Team.objects.count(), 1)

    @patch("invites.views._push")
    def test_message_validation_and_play_compatibility(self, push):
        self.sign_in(self.sender)
        for message in ("", " ", "x"*201, 12):
            self.assertEqual(self.send(message=message).status_code, 400)
        self.assertEqual(self.send(recipient_ids=[self.sender.pk]).status_code, 400)
        self.assertFalse(Invitation.objects.exists())
        self.assertEqual(self.send(invite_type="play").status_code, 200)
        inv = Invitation.objects.get()
        self.sign_in(self.recipient)
        self.assertEqual(self.client.post(reverse("invites:read", args=[inv.token])).status_code, 404)
        self.assertEqual(self.client.post(reverse("invites:accept", args=[inv.token])).status_code, 200)
        inv.refresh_from_db()
        self.assertEqual(inv.status, Invitation.STATUS_ACCEPTED)

    @patch("invites.views._push")
    def test_new_message_mutations_require_csrf(self, push):
        client = self.sign_in(self.sender, Client(enforce_csrf_checks=True))
        data = json.dumps({"invite_type":"message","recipient_ids":[self.recipient.pk],"message":"Hi"})
        url = reverse("invites:send")
        self.assertEqual(client.post(url,data,content_type="application/json").status_code,403)
        self.assertEqual(client.get(reverse("invites:hub")).status_code,200)
        csrf = client.cookies["csrftoken"].value
        self.assertEqual(client.post(url,data,content_type="application/json",HTTP_X_CSRFTOKEN=csrf).status_code,200)
        inv = Invitation.objects.get()
        client = self.sign_in(self.recipient,client)
        read = reverse("invites:read",args=[inv.token])
        self.assertEqual(client.post(read).status_code,403)
        self.assertEqual(client.post(read,HTTP_X_CSRFTOKEN=csrf).status_code,200)

    def test_conversation_is_private_chronological_and_bounded(self):
        rows = []
        for i in range(24):
            rows.append(Invitation.objects.create(
                sender=self.sender if i % 2 == 0 else self.recipient,
                recipient=self.recipient if i % 2 == 0 else self.sender,
                invite_type="message", message=str(i)))
        private = Invitation.objects.create(sender=self.recipient, recipient=self.other,
                                            invite_type="message", message="private")
        play = Invitation.objects.create(sender=self.recipient, recipient=self.sender,
                                         invite_type="play", message="play")
        url = reverse("invites:conversation", args=[self.recipient.pk])
        self.assertEqual(self.client.post(url).status_code, 401)
        self.sign_in(self.sender)
        result = self.client.post(url).json()
        self.assertEqual([x["message"] for x in result["messages"]], [str(i) for i in range(4,24)])
        self.assertEqual([x["outgoing"] for x in result["messages"]], [i % 2 == 0 for i in range(4,24)])
        self.assertTrue(result["has_more"])
        self.assertEqual(result["read_count"], 10)
        older = self.client.post(url + "?before=" + str(rows[4].pk)).json()
        self.assertEqual([x["message"] for x in older["messages"]], ["0","1","2","3"])
        self.assertFalse(older["has_more"])
        self.assertEqual(older["read_count"], 2)
        self.assertEqual(self.client.post(url + "?before=" + str(private.pk)).status_code,400)
        self.assertEqual(self.client.post(url).json()["read_count"], 0)
        private.refresh_from_db()
        play.refresh_from_db()
        self.assertEqual(private.status, "pending")
        self.assertEqual(play.status, "pending")
        self.assertEqual(Invitation.objects.filter(sender=self.sender,invite_type="message",status="pending").count(),12)
        self.sign_in(self.other)
        result = self.client.post(reverse("invites:conversation", args=[self.sender.pk])).json()
        self.assertEqual(result["messages"], [])

    def test_conversation_requires_csrf(self):
        client = self.sign_in(self.sender, Client(enforce_csrf_checks=True))
        url = reverse("invites:conversation", args=[self.recipient.pk])
        self.assertEqual(client.post(url).status_code,403)
        self.assertEqual(client.get(reverse("invites:hub")).status_code,200)
        csrf = client.cookies["csrftoken"].value
        self.assertEqual(client.post(url, HTTP_X_CSRFTOKEN=csrf).status_code,200)
        self.assertEqual(client.get(url).status_code,405)

    def test_mobile_composer_and_legacy_actions_present(self):
        self.sign_in(self.sender)
        response = self.client.get(reverse("invites:hub"))
        self.assertContains(response, '<textarea id="ih-message"')
        self.assertContains(response, 'ih-type-row ih-main-types')
        self.assertContains(response, 'id="ih-conversation-list"')
        self.assertContains(response, 'id="btn-type-play"')
        self.assertContains(response, 'id="btn-type-team"')
        self.assertContains(response, 'id="ih-qr-scan-btn"')
        self.assertContains(response, 'id="pfc-invite-btn"')

    @patch("invites.views._push")
    def test_bulk_message_cap_and_private_delivery(self, push):
        from invites.limits import MAX_RECIPIENTS
        self.sign_in(self.sender)
        peers = [self.recipient, self.other] + [
            Player.objects.create(name=f"Bulk {i}", team=self.sender.team)
            for i in range(MAX_RECIPIENTS - 1)]
        ids = [p.pk for p in peers]
        self.assertEqual(self.send(recipient_ids=ids).status_code, 400)
        self.assertEqual(self.send(recipient_ids=ids[:MAX_RECIPIENTS], message="Come play").status_code, 200)
        self.assertEqual(Invitation.objects.filter(invite_type="message",session__isnull=True).count(), MAX_RECIPIENTS)
        self.assertEqual(push.call_count, MAX_RECIPIENTS)
        thread = self.client.post(reverse("invites:conversation", args=[self.recipient.pk])).json()
        self.assertEqual([x["recipient_id"] for x in thread["messages"]], [self.recipient.pk])
        self.assertEqual(TeamBuildSession.objects.count(), 0)
        self.assertEqual(self.send(invite_type="play", recipient_ids=ids).status_code, 400)

    @patch("invites.views._push")
    def test_larger_normal_and_qr_team_size(self, push):
        from invites.limits import MAX_GROUP_SIZE
        self.sign_in(self.sender)
        peers = [self.recipient, self.other] + [
            Player.objects.create(name=f"Teammate {i}", team=self.sender.team) for i in range(5)]
        ids = [p.pk for p in peers]
        self.assertEqual(self.send(invite_type="team_build", build_type="normal", target_size=9,
                                   recipient_ids=ids).status_code, 400)
        self.assertEqual(self.send(invite_type="team_build", build_type="normal", target_size=MAX_GROUP_SIZE+1,
                                   recipient_ids=ids).status_code, 400)
        result = self.send(invite_type="team_build", build_type="normal", target_size=8, recipient_ids=ids)
        self.assertEqual(result.status_code, 200)
        session = TeamBuildSession.objects.get(pk=result.json()["session_id"])
        self.assertEqual(session.target_size, 8)
        self.assertEqual(session.invitations.count(), 7)
        qr = reverse("invites:qr_start_session")
        self.assertEqual(self.client.post(qr, {"target_size":MAX_GROUP_SIZE+1}, content_type="application/json").status_code, 400)
        response = self.client.post(qr, {"target_size":MAX_GROUP_SIZE}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["target_size"], MAX_GROUP_SIZE)
        hub = self.client.get(reverse("invites:hub"))
        self.assertContains(hub, 'id="ih-multi-message"')
        self.assertContains(hub, 'type="number" id="ih-target-size"')
