from django.test import TestCase
from billboard.models import BillboardEntry
from friendly_games.models import PlayerCodename
from teams.models import Player
from community.models import BusinessCategory, EvidenceBusinessReview, Sponsor, LedgerTransaction
from community.review_questionnaires import questionnaire
from community.review_storage import submit_review
from community.review_readout import business_readout
from community.tests import make_players


class EvidenceStorageTests(TestCase):
    def setUp(self):
        self.players = make_players()
        self.players += [Player.objects.create(name=f"Extra {i}", team=self.players[0].team)
                         for i in range(2)]
        self.category, _ = BusinessCategory.objects.get_or_create(key="food")
        self.businesses = []
        for i in range(5):
            b = Sponsor.objects.create(name=f"Review business {i}", discoverable=True,
                                       presence_enabled=True, public_address="Athens",
                                       latitude=37.99, longitude=23.73)
            b.categories.add(self.category)
            self.businesses.append(b)
        self.answers = {q.key: "yes" for q in questionnaire(["food"])}

    def visit(self, b, p):
        code = PlayerCodename.objects.get_or_create(player=p)[0].codename
        return BillboardEntry.objects.create(codename=code, business=b,
            action_type="AT_BUSINESS", location_verification="normal_radius",
            presence_source="manual", is_active=False)

    def submit(self, b, p):
        return submit_review(business=b, player=p, answers=self.answers, personal_score=5)

    def test_visit_required_and_no_duplicate(self):
        b, p = self.businesses[0], self.players[0]
        with self.assertRaises(ValueError):
            self.submit(b, p)
        self.visit(b, p)
        row, result = self.submit(b, p)
        self.assertEqual(result.score, 5)
        self.assertEqual(row.answers, self.answers)
        with self.assertRaises(ValueError):
            self.submit(b, p)
        self.assertEqual(EvidenceBusinessReview.objects.count(), 1)
        self.assertFalse(LedgerTransaction.objects.exists())
        self.assertIsNone(business_readout(b))

    def test_publication_and_category_change(self):
        for b in self.businesses:
            for p in self.players:
                self.visit(b, p)
                self.submit(b, p)
        result = business_readout(self.businesses[0])
        self.assertEqual(result["score"], 5)
        self.assertEqual(result["color"], "green")
        self.assertEqual(result["reviewer_count"], 5)
        self.assertTrue(all(q["positive_fraction"] == 1 for q in result["questions"]))
        self.assertNotIn("reviewers", result)
        self.businesses[1].categories.clear()
        self.assertIsNone(business_readout(self.businesses[0]))
