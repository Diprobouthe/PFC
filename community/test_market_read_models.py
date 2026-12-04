from django.db.models import Model
from django.db.models.fields.files import FieldFile
from django.test import TestCase
from django.urls import reverse

from .market_views import offer_rows, order_rows
from .models import MarketOffer, MarketOrder
from .test_market import MarketFixture


class MarketReadModelTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()

    def assert_plain(self, value):
        self.assertNotIsInstance(value, (Model, FieldFile))
        if isinstance(value, dict):
            for item in value.values():
                self.assert_plain(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self.assert_plain(item)

    def test_offer_rows_resolve_image_without_model_instances(self):
        self.offer.image = "community/offers/test.jpg"
        self.offer.save(update_fields=["image"])
        row = offer_rows(MarketOffer.objects.all())[0]
        self.assert_plain(row)
        self.assertEqual(row["offer"]["pk"], self.offer.pk)
        self.assertEqual(row["offer"]["get_category_display"], self.offer.get_category_display())
        self.assertEqual(row["offer"]["image"]["url"], self.offer.image.url)
        self.assertEqual(row["revision"], self.offer.updated_at.isoformat())

    def test_orders_flatten_relationships_and_preserve_display(self):
        order = self.buy()
        row = order_rows(MarketOrder.objects.all())[0]
        self.assert_plain(row)
        self.assertEqual(row["order"]["pk"], order.pk)
        self.assertEqual(row["order"]["buyer"]["name"], self.b.name)
        self.assertEqual(row["order"]["get_status_display"], order.get_status_display())
        self.assertEqual(row["order"]["closed_by"]["name"], "")

    def test_wallet_history_plain_and_private(self):
        self.buy()
        session = self.client.session
        session["player_codename"] = self.cb
        session.save()
        response = self.client.get(reverse("community:wallet"))
        self.assertContains(response, "-40 CB")
        self.assert_plain(response.context["history"])
