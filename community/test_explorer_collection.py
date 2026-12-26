from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from .models import Sponsor, PlaceDiscovery
from .tests import make_players
from .review_questionnaires import QUESTIONNAIRES, VERSION


class ExplorerCollectionTests(TestCase):
    def setUp(self):
        self.a, self.b, _ = make_players()
        self.place = Sponsor.objects.create(name="Private discovery", is_active=False)
        self.item = PlaceDiscovery.objects.create(player=self.a, sponsor=self.place,
            category_key="food", questionnaire_version=VERSION,
            answers={q.key: "yes" for q in QUESTIONNAIRES["food"]})
        self.url = reverse("community:explorer_collection")

    def test_owner_only_and_explicit_proposal(self):
        self.assertEqual(self.client.get(self.url).status_code, 403)
        with patch("community.explorer_views._get_current_player", return_value=self.b):
            self.assertNotContains(self.client.get(self.url), self.place.name)
            self.assertEqual(self.client.post(self.url, {"action": "propose",
                "discovery": self.item.pk}).status_code, 404)
        self.item.refresh_from_db()
        self.assertIsNone(self.item.proposed_at)
        with patch("community.explorer_views._get_current_player", return_value=self.a):
            self.assertContains(self.client.get(self.url), self.place.name)
            self.assertEqual(self.client.post(self.url, {"action": "propose",
                "discovery": self.item.pk}).status_code, 302)
            self.item.refresh_from_db()
            self.assertIsNotNone(self.item.proposed_at)
            self.assertEqual(self.client.post(self.url, {"action": "remove",
                "discovery": self.item.pk}).status_code, 302)
            self.assertNotContains(self.client.get(self.url), self.place.name)
        self.item.refresh_from_db()
        self.assertFalse(self.item.saved)
        self.assertIsNotNone(self.item.proposed_at)
        self.place.refresh_from_db()
        self.assertFalse(self.place.discoverable)
