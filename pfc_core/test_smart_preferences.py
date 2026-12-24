from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from django.utils.translation import override
from teams.models import Team, Player, PlayerProfile
from .smart_preferences import GROUPS, KEYS

class SmartPreferenceTests(TestCase):
    def setUp(self):
        team = Team.objects.create(name="Preference test")
        self.player = Player.objects.create(name="One", team=team)
        self.other = Player.objects.create(name="Two", team=team)
        self.url = reverse("smart_save_preferences")

    def send(self, key, value, player=None):
        with patch("pfc_core.smart_discovery._session_player", return_value=player or self.player):
            return self.client.post(self.url, {"key":key,"value":value}, content_type="application/json")

    def test_partial_update_and_clear(self):
        self.assertEqual(self.send("clean",3).status_code,200)
        self.assertEqual(self.send("learn",2).status_code,200)
        self.assertEqual(PlayerProfile.objects.get(player=self.player).smart_preferences,{"clean":3,"learn":2})
        self.assertEqual(self.send("clean",None).status_code,200)
        self.assertEqual(PlayerProfile.objects.get(player=self.player).smart_preferences,{"learn":2})

    def test_isolation_and_validation(self):
        self.send("clean",3)
        self.send("clean",1,self.other)
        for key,value in [("invalid",2),("clean",True),("clean",4),("clean","2")]:
            self.assertEqual(self.send(key,value).status_code,400)
        self.assertEqual(PlayerProfile.objects.get(player=self.player).smart_preferences,{"clean":3})
        self.assertEqual(PlayerProfile.objects.get(player=self.other).smart_preferences,{"clean":1})

    def test_requires_session_and_post(self):
        self.assertEqual(self.client.post(self.url,{"key":"clean","value":2},content_type="application/json").status_code,401)
        self.assertEqual(self.client.get(self.url).status_code,405)

    def test_question_count(self):
        self.assertEqual(len(KEYS),20)
        self.assertEqual(len(GROUPS),4)
