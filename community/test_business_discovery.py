import json
import uuid
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory

from PIL import Image

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from .admin import SponsorForm
from .discount_redemption import issue_qr, preview, redeem, token_for
from .discount_services import issue_pass
from .models import BusinessRating, DiscountPolicy, DiscountRollout, Sponsor
from .partner_access import configure_access
from .test_market import MarketFixture
from .tests import award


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
        self.assertNotContains(response, self.business.name)
        self.assertNotContains(response, 'id="nearby-venue-data"')
        data = self.client.post(reverse("community:nearby_businesses_search"),
            json.dumps({"latitude": 37.98, "longitude": 23.72, "radius": 5}),
            content_type="application/json")
        self.assertEqual(data.status_code, 200)
        self.assertEqual(data.json()["venues"], [{
            "id": self.business.pk, "name": self.business.name,
            "address": self.business.public_address,
            "latitude": 37.98, "longitude": 23.72, "detail_url": self.detail_url,
        }])
        self.assertContains(response, 'data-auto-locate="true"')
        self.assertContains(response, 'id="r5" value="5" checked')
        self.assertContains(response, 'class="nearby-radius-options"')
        self.assertContains(response, 'for="r5">5</label>')
        self.assertNotContains(response, 'for="r5">5 km</label>')
        html = response.content.decode()
        self.assertLess(html.index('id="nearby-results"'), html.index("Distances are straight-line estimates."))
        self.assertContains(response, reverse("community:business_directory"))
        self.assertContains(self.client.get(reverse("community:business_directory")), self.detail_url)
        self.assertFalse(data.json()["truncated"])
        self.assertContains(self.client.get(self.detail_url), "google.com/maps/dir/")
        self.assertContains(self.client.get(reverse("home")), self.nearby_url + "?locate=1")

    def test_existing_partners_require_complete_details_to_publish(self):
        private = SponsorForm(data={"name": "Older business", "is_active": True})
        self.assertTrue(private.is_valid(), private.errors)
        self.assertFalse(private.save().discoverable)
        incomplete = SponsorForm(data={"name": "No location", "is_active": True, "discoverable": True})
        self.assertFalse(incomplete.is_valid())
        self.assertIn("requires a public address and coordinates", incomplete.non_field_errors()[0])

    def test_optional_public_url_can_be_set_changed_and_removed(self):
        data = {
            "name": self.business.name, "is_active": True, "discoverable": True,
            "public_address": self.business.public_address,
            "latitude": self.business.latitude, "longitude": self.business.longitude,
        }
        self.assertNotContains(self.client.get(self.detail_url), 'id="business-website"')
        for url in ("https://www.instagram.com/example/", "https://example.com/menu?a=1&b=2", ""):
            with self.subTest(url=url):
                form = SponsorForm(data={**data, "public_url": url}, instance=self.business)
                self.assertTrue(form.is_valid(), form.errors)
                self.business = form.save()
                self.business.refresh_from_db()
                self.assertEqual(self.business.public_url, url)
                response = self.client.get(self.detail_url)
                self.assertContains(response, "google.com/maps/dir/")
                if url:
                    self.assertContains(response, f'href="{escape(url)}" target="_blank" rel="noopener noreferrer"')
                    self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "el"
                    self.assertContains(self.client.get(self.detail_url), "Επίσκεψη στην ιστοσελίδα")
                else:
                    self.assertNotContains(response, 'id="business-website"')

    def test_public_url_rejects_non_http_schemes(self):
        for url in ("javascript:alert(1)", "ftp://example.com/file", "data:text/html,test"):
            with self.subTest(url=url):
                form = SponsorForm(data={"name": "Partner", "public_url": url})
                self.assertFalse(form.is_valid())
                self.assertIn("public_url", form.errors)

    def test_home_nearby_buttons_follow_selected_language(self):
        for language, courts, businesses, nearby in (
            ("en", "Courts", "Businesses", "Nearby"),
            ("el", "Γήπεδα", "Επιχειρήσεις", "Κοντά μου"),
        ):
            with self.subTest(language=language):
                self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                response = self.client.get(reverse("home"))
                self.assertContains(response, f'<i class="fas fa-map-marker-alt" aria-hidden="true"></i><span>{courts}</span>')
                self.assertContains(response, f'<i class="fas fa-store" aria-hidden="true"></i><span>{businesses}</span>')
                self.assertContains(response, f'class="home-card-label home-nearby-label">{nearby}</div>')
                self.assertContains(response, reverse("nearby_courts") + "?locate=1")
                self.assertContains(response, self.nearby_url + "?locate=1")

    def test_greek_directory(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "el"
        self.assertContains(self.client.get(self.nearby_url), "Βρες επιχείρηση κοντά μου")
        self.assertContains(self.client.get(self.detail_url), "Πληροφορίες")
        self.assertContains(self.client.get(self.detail_url), "Κριτικές")
        self.assertContains(self.client.get(self.detail_url), "Οδηγίες")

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
        session["session_active"] = True
        session.save()
        self.assertContains(self.client.get(self.detail_url), self.offer.title)
        profile = self.client.get(self.detail_url)
        self.assertContains(profile, 'class="nav-link active" id="business-info-tab"')
        self.assertContains(profile, 'class="nav-link" id="business-offers-tab"')
        self.assertContains(profile, 'class="business-tier business-tier-bronze"')
        self.assertNotContains(profile, 'class="business-tier business-tier-silver"')
        self.assertNotContains(profile, 'class="business-tier business-tier-gold"')
        nav = profile.content.decode().split('class="pfc-bottom-nav', 1)[1].split('</nav>', 1)[0]
        self.assertIn(reverse("community:discount_privileges"), nav)
        self.assertIn(reverse("community:wallet"), nav)
        self.assertNotIn(reverse("practice:practice_home"), nav)
        self.assertNotIn(reverse("friendly_games:create_game"), nav)
        directory = self.client.get(reverse("community:business_directory"))
        self.assertContains(directory, self.nearby_url + "?locate=1")
        market = self.client.get(reverse("community:market"))
        self.assertContains(market, f'href="{reverse("community:wallet")}"')
        self.assertNotContains(market, self.nearby_url + "?locate=1")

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

    def test_public_profile_shows_cover_and_description_without_offers(self):
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            photo = BytesIO()
            Image.new("RGB", (1320, 220), "blue").save(photo, format="PNG")
            form = SponsorForm(
                data={
                    "name": self.business.name, "is_active": True, "discoverable": True,
                    "public_address": self.business.public_address,
                    "latitude": self.business.latitude, "longitude": self.business.longitude,
                    "public_description": "Coffee and breakfast by the park.",
                },
                files={"public_photo": SimpleUploadedFile("cover.png", photo.getvalue())},
                instance=self.business,
            )
            self.assertTrue(form.is_valid(), form.errors)
            saved = form.save()
            with Image.open(saved.public_photo.path) as stored:
                self.assertEqual(stored.format, "JPEG")
                self.assertEqual(stored.width, 1200)
            response = self.client.get(self.detail_url)
            self.assertContains(response, saved.public_photo.url)
            self.assertContains(response, "Coffee and breakfast by the park.")
            self.assertContains(response, "No ratings yet")

    def test_rating_requires_confirmed_use_for_same_player_and_business(self):
        self.setup_market()
        configure_access(self.business, pin="74196382")
        self.offer.sponsor = self.business
        self.offer.euro_price = Decimal("10")
        self.offer.bronze_price = Decimal("8")
        self.offer.save()
        DiscountRollout.objects.filter(pk=1).update(mode=DiscountRollout.Mode.LIVE)
        policy = DiscountPolicy.objects.create(
            tier=DiscountPolicy.Tier.BRONZE, cost_units=5000, duration_days=7,
            enabled=True, created_by=self.a,
        )
        award(self.b)
        privilege = issue_pass(player_id=self.b.pk, policy_id=policy.pk, pass_id=uuid.uuid4())
        qr = issue_qr(player_id=self.b.pk, pass_id=privilege.pk)
        rating = {"stars": "4.5", "comment": "Good coffee", "player": self.a.pk}
        self.assertEqual(self.client.post(self.detail_url, rating).status_code, 403)

        session = self.client.session
        session["player_codename"] = self.cb
        session.save()
        self.assertNotContains(self.client.get(self.detail_url), "Save rating")
        self.assertEqual(self.client.post(self.detail_url, rating).status_code, 403)
        access = self.business.partner_access
        _, _, _, confirmation = preview(access_id=access.pk, version=access.version, token=token_for(qr))
        self.assertEqual(self.client.post(self.detail_url, rating).status_code, 403)
        redeem(access_id=access.pk, version=access.version, confirmation=confirmation)

        other = Sponsor.objects.create(
            name="Other business", discoverable=True, public_address="Athens",
            latitude=Decimal("37.98"), longitude=Decimal("23.72"),
        )
        other_url = reverse("community:business_detail", args=[other.pk])
        self.assertEqual(self.client.post(other_url, rating).status_code, 403)
        invalid = self.client.post(self.detail_url, {**rating, "stars": "4.1"})
        self.assertEqual(invalid.status_code, 400)
        self.assertContains(invalid, 'class="nav-link active" id="business-reviews-tab"', status_code=400)
        self.assertContains(invalid, '<details class="mt-3" open>', status_code=400)
        self.assertFalse(BusinessRating.objects.exists())

        self.assertContains(self.client.get(self.detail_url), "Save rating")
        self.assertRedirects(self.client.post(self.detail_url, rating), self.detail_url)
        public_review = Client().get(self.detail_url)
        self.assertContains(public_review, "Good coffee")
        self.assertContains(public_review, "fa-star-half-alt")
        self.assertEqual(public_review.context["rating_count"], 1)
        self.assertEqual(public_review.context["average_rating"], 4.5)
        self.assertEqual(BusinessRating.objects.get().player, self.b)

        # A recorded use remains reviewable if offers end or the privilege service pauses.
        self.offer.is_active = False
        self.offer.save(update_fields=["is_active"])
        DiscountRollout.objects.filter(pk=1).update(mode=DiscountRollout.Mode.DISABLED)
        self.assertRedirects(self.client.post(self.detail_url, {**rating, "stars": "5.0"}), self.detail_url)
        self.assertEqual(BusinessRating.objects.count(), 1)
        self.assertEqual(BusinessRating.objects.get().stars, 5)
        session = self.client.session
        session["player_codename"] = self.cc
        session.save()
        self.assertEqual(self.client.post(self.detail_url, rating).status_code, 403)

    def test_description_formats_bold_without_allowing_html(self):
        self.business.public_description = "**Fresh coffee** <script>alert(1)</script>"
        self.business.save(update_fields=["public_description"])
        response = self.client.get(self.detail_url)
        self.assertContains(response, "<strong>Fresh coffee</strong>")
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, 'class="nav-link active" id="business-info-tab"')
        self.assertNotContains(response, 'id="business-offers-tab"')

    def test_pfc_pick_is_public_only_until_expiry(self):
        pick = Sponsor.objects.create(name="Pilot Pick", is_active=False, discoverable=True,
            public_address="Athens", latitude=Decimal("37.98"), longitude=Decimal("23.72"),
            pick_expires_at=timezone.now()+timedelta(days=30))
        url = reverse("community:business_detail", args=[pick.pk])
        self.assertContains(self.client.get(url), "PFC Pick")
        self.assertContains(self.client.get(reverse("community:business_directory")), pick.name)
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        pick.pick_expires_at = timezone.now()-timedelta(seconds=1)
        pick.save(update_fields=["pick_expires_at"])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(reverse("community:business_directory")), pick.name)


class PickImportTests(TestCase):
    def test_preview_import_repeat_and_invalid_batch(self):
        from .pick_import import import_picks
        from django.core.exceptions import ValidationError
        from .models import SponsorAccess, Wallet
        rows = [{"name": "Pick A", "category": "food", "address": "Athens"},
                {"name": "Pick B", "category": "shopping", "address": "Athens",
                 "latitude": 37.98, "longitude": 23.72}]
        def upload(data):
            return BytesIO(json.dumps(data).encode())
        self.assertEqual(import_picks(upload(rows))["created"], 2)
        self.assertFalse(Sponsor.objects.filter(name__startswith="Pick ").exists())
        self.assertEqual(import_picks(upload(rows), apply=True)["unpublished"], 1)
        a = Sponsor.objects.get(name="Pick A")
        b = Sponsor.objects.get(name="Pick B")
        self.assertFalse(a.discoverable)
        self.assertTrue(b.discoverable)
        self.assertFalse(a.is_active or b.is_active)
        self.assertEqual(b.categories.get().key, "shopping")
        self.assertFalse(SponsorAccess.objects.filter(sponsor__in=[a,b]).exists())
        self.assertFalse(Wallet.objects.filter(sponsor__in=[a,b]).exists())
        self.assertEqual(import_picks(upload(rows), apply=True)["skipped"], 2)
        with self.assertRaises(ValidationError):
            import_picks(upload([{"name":"New", "category":"food"},
                                 {"name":"Invalid", "category":"bad"}]), apply=True)
        self.assertFalse(Sponsor.objects.filter(name="New").exists())

    def test_import_admin_requires_superuser(self):
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.create_user(username="pick-staff", is_staff=True)
        self.client.force_login(user)
        url = reverse("admin:community_sponsor_import_picks")
        self.assertEqual(self.client.get(url).status_code, 403)
        user.is_superuser = True
        user.save(update_fields=["is_superuser"])
        self.assertContains(self.client.get(url), "Preview JSON")
        response = self.client.post(url, {"mode": "import", "file": SimpleUploadedFile(
            "picks.json", b'[{"name":"Admin Pick","category":"food"}]')})
        self.assertContains(response, "Imported")
        self.assertFalse(Sponsor.objects.get(name="Admin Pick").is_active)

    def test_same_name_different_addresses_and_repeat(self):
        from .pick_import import import_picks
        from django.core.exceptions import ValidationError
        rows = [{"name": "Chain", "category": "food", "address": address}
                for address in ("Athens 1", "Athens 2")]
        def upload(data):
            return BytesIO(json.dumps(data).encode())
        self.assertEqual(import_picks(upload(rows), apply=True)["created"], 2)
        self.assertEqual(Sponsor.objects.filter(name="Chain").count(), 2)
        self.assertEqual(import_picks(upload(rows), apply=True)["skipped"], 2)
        with self.assertRaises(ValidationError):
            import_picks(upload([rows[0], rows[0]]), apply=True)
