from django.core.exceptions import ValidationError
from django.test import TestCase
from .models import Sponsor, PlaceDiscovery, ExplorerDecision
from .tests import make_players
from .explorer_moderation import decide


class ExplorerModerationTests(TestCase):
    def setUp(self):
        self.a, self.b, _ = make_players()
        self.place = Sponsor.objects.create(name="Discovery", is_active=False,
            public_address="Athens", latitude=37.98, longitude=23.72)
        self.item = PlaceDiscovery.objects.create(sponsor=self.place, player=self.a)

    def test_private_save_cannot_be_approved(self):
        with self.assertRaises(ValidationError):
            decide(self.place.pk, approved=True)
        self.assertFalse(ExplorerDecision.objects.exists())

    def test_approval_and_repeat(self):
        from django.utils import timezone
        self.item.proposed_at = timezone.now()
        self.item.save()
        decision = decide(self.place.pk, approved=True)
        self.place.refresh_from_db()
        self.assertTrue(self.place.discoverable)
        self.assertFalse(self.place.is_active)
        self.assertEqual(decision.discovery_id, self.item.pk)
        with self.assertRaises(ValidationError):
            decide(self.place.pk, approved=True)

    def test_rejection_does_not_publish(self):
        from django.utils import timezone
        self.item.proposed_at = timezone.now()
        self.item.save()
        decide(self.place.pk, approved=False)
        self.place.refresh_from_db()
        self.assertFalse(self.place.discoverable)
        self.assertIsNone(self.place.pick_expires_at)
