from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .admin import SponsorForm
from .models import DiscountRollout, Sponsor
from .partner_access import configure_access
from .test_market import MarketFixture


class BusinessDiscoveryTests(MarketFixture, TestCase):
    def setUp(self):
        self.business = Sponsor.objects.create(
            name="Published café", public_address="Busgou 12, Athens",
            latitude=Decimal("37.980000"), longitude=Decimal("23.720000"),
            discoverable=True,
        )
        self.nearby_url = reverse("community:nearby_businesses")
        self.detail_url = reverse("community:business_detail", args=[self.business.pk])

    def test_public_directory_without_offers_only_includes_published_locations(self):
        for name, changes in (
            ("Private business", {"discoverable": False}),
            ("Inactive business", {"is_active": False}),
            ("Missing coordinates", {"latitude": None}),
            ("Invalid coordinates", {"latitude": Decimal("91")}),
            ("Missing address", {"public_address": ""}),
        ):
            fields = {
                "public_address": "Athens", "latitude": Decimal("38"),
                "longitude": Decimal("23.75"), "discoverable": True,
                **changes,
            }
            hidden = Sponsor.objects.create(name=name, **fields)
            self.assertEqual(self.client.get(reverse(
                "community:business_detail", args=[hidden.pk],
            )).status_code, 404)

        response = self.client.get(self.nearby_url + "?locate=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["nearby_venues"], [{
            "id": self.business.pk, "name": self.business.name,
            "address": self.business.public_address,
            "latitude": 37.98, "longitude": 23.72, "detail_url": self.detail_url,
        }])
        self.assertContains(response, 'data-auto-locate="true"')
        self.assertContains(response, 'id="r5" value="5" checked')
        self.assertContains(response, self.detail_url)
        self.assertContains(self.client.get(self.detail_url), "google.com/maps/dir/")
        self.assertContains(self.client.get(reverse("home")), self.nearby_url + "?locate=1")

    def test_existing_partners_require_complete_details_to_publish(self):
        private = SponsorForm(data={"name": "Older business", "is_active": True})
        self.assertTrue(private.is_valid(), private.errors)
        self.assertFalse(private.save().discoverable)
        incomplete = SponsorForm(data={"name": "No location", "is_active": True, "discoverable": True})
        self.assertFalse(incomplete.is_valid())
        self.assertIn("requires a public address and coordinates", incomplete.non_field_errors()[0])

    def test_greek_directory(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "el"
        self.assertContains(self.client.get(self.nearby_url), "Βρες επιχείρηση κοντά μου")

    def test_offers_respect_privilege_access_rollout_and_stock(self):
        self.setup_market()
        configure_access(self.business, pin="74196382")
        self.offer.sponsor = self.business
        self.offer.euro_price = Decimal("10")
        self.offer.bronze_price = Decimal("8")
        self.offer.save()
        rollout = DiscountRollout.objects.get(pk=1)
        rollout.mode = DiscountRollout.Mode.LIVE
        rollout.save(update_fields=["mode"])
        self.assertNotContains(self.client.get(self.detail_url), self.offer.title)
        self.assertNotContains(self.client.get(self.nearby_url), self.offer.title)

        session = self.client.session
        session["player_codename"] = self.cb
        session.save()
        self.assertContains(self.client.get(self.detail_url), self.offer.title)
        self.assertContains(self.client.get(reverse("community:market")), self.nearby_url + "?locate=1")

        rollout.mode = DiscountRollout.Mode.TESTING
        rollout.player_ids = [self.a.pk]
        rollout.sponsor_ids = [self.business.pk]
        rollout.save(update_fields=["mode", "player_ids", "sponsor_ids"])
        self.assertNotContains(self.client.get(self.detail_url), self.offer.title)

        rollout.player_ids = [self.b.pk]
        rollout.save(update_fields=["player_ids"])
        self.assertContains(self.client.get(self.detail_url), self.offer.title)
        self.offer.expires_at = timezone.now() - timedelta(seconds=1)
        self.offer.save(update_fields=["expires_at"])
        self.assertNotContains(self.client.get(self.detail_url), self.offer.title)
        self.offer.expires_at = None
        self.offer.available_quantity = 0
        self.offer.save(update_fields=["expires_at", "available_quantity"])
        self.assertNotContains(self.client.get(self.detail_url), self.offer.title)
        self.assertContains(self.client.get(self.detail_url), self.business.name)
