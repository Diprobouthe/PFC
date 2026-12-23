"""The Community Market follows the request locale, not server startup locale."""
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from .discount_services import publish_policy
from .discount_views import PolicyForm, RolloutForm
from .market_views import OfferForm
from .models import DiscountRollout
from .test_market import MarketFixture
from .tests import award


class MarketGreekTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        award(self.a)
        self.offer.euro_price = 25
        self.offer.gold_price = 14
        self.offer.save()
        DiscountRollout.objects.update_or_create(pk=1, defaults={"mode": "live"})
        publish_policy(actor_id=self.a.pk, tier="gold", cost_units=5000,
            duration_days=7, max_uses=None, max_uses_per_partner=None, enabled=True)
        session = self.client.session
        session["player_codename"] = self.ca
        session.save()

    def set_language(self, code):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = code

    def test_market_navigation_and_treasury_follow_locale(self):
        self.set_language("el")
        response = self.client.get(reverse("community:market"))
        self.assertContains(response, "Αγορά κοινότητας")
        self.assertContains(response, "Οι συλλογικές αγορές μου")
        response = self.client.get(reverse("community:wallet"))
        self.assertContains(response, "Εκπτωτικά προνόμια")
        self.assertContains(response, "Δωρεά CB")
        self.set_language("en")
        response = self.client.get(reverse("community:market"))
        self.assertContains(response, "Community Market")
        response = self.client.get(reverse("community:wallet"))
        self.assertContains(response, "Discount privileges")
        self.assertContains(response, "Donate CB")

    def test_privilege_and_manager_pages_in_greek(self):
        self.set_language("el")
        response = self.client.get(reverse("community:discount_privileges"))
        self.assertContains(response, "Σύγκριση τρεχουσών τιμών")
        self.assertContains(response, "Απεριόριστες")
        self.assertContains(response, "Gold")
        self.assertContains(response, "Ενεργοποίηση Gold")
        response = self.client.get(reverse("community:discount_rollout"))
        self.assertContains(response, "Ενεργοποίηση υπηρεσίας προνομίων")
        self.assertContains(response, "Πάροχοι δοκιμής")
        self.assertContains(response, "Συμπερίληψη της πετΑ")
        response = self.client.get(reverse("community:discount_internal_desk"))
        self.assertContains(response, "Σάρωση QR εκπτωτικού προνομίου")
        self.assertContains(response, "Πρόσφατες επιβεβαιωμένες χρήσεις")

    def test_form_labels_are_lazy_and_compiled_catalog_is_available(self):
        with translation.override("el"):
            self.assertEqual(str(PolicyForm().fields["cost"].label), "Κόστος ενεργοποίησης (CB)")
            self.assertEqual(str(OfferForm().fields["gold_price"].label), "Τελική τιμή Gold (€)")
            self.assertEqual(str(RolloutForm().fields["internal_testing"].label), "Συμπερίληψη της πετΑ ως παρόχου στη δοκιμή")
        with translation.override("en"):
            self.assertEqual(str(PolicyForm().fields["cost"].label), "Activation cost (CB)")
            self.assertEqual(str(OfferForm().fields["gold_price"].label), "Gold final price (€)")
