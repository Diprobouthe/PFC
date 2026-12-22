from django.test import Client, TestCase
from django.urls import reverse

from .models import BusinessCategory, LedgerTransaction, MarketOffer, Sponsor
from .test_market import MarketFixture


class BusinessCategoryManagementTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        self.business = Sponsor.objects.create(
            name="Category café", public_address="Athens", latitude=38,
            longitude=23.7, discoverable=True,
        )
        self.other = Sponsor.objects.create(name="Other partner")
        self.offer.sponsor = self.business
        self.offer.save()
        self.second = MarketOffer.objects.create(
            title="Another café offer", description="Service", category="service",
            price_units=1000, available_quantity=1, sponsor=self.business,
            created_by=self.a, updated_by=self.a,
        )
        self.manage_url = reverse("community:business_categories_manage")
        self.edit_url = reverse("community:business_categories_edit", args=[self.business.pk])
        self.login(self.ca)

    def login(self, code, client=None):
        client = client or self.client
        session = client.session
        session["player_codename"] = code
        session.save()

    def test_manager_links_and_search(self):
        self.assertContains(self.client.get(reverse("community:market_manage")), self.manage_url)
        self.assertContains(self.client.get(reverse("community:offer_edit", args=[self.offer.pk])), self.edit_url)
        self.assertContains(self.client.get(reverse("community:offer_create")), self.manage_url)
        response = self.client.get(self.manage_url, {"q": "Category café"})
        self.assertContains(response, self.edit_url)
        self.assertNotContains(response, self.other.name)
        self.assertContains(self.client.get(self.edit_url), 'name="categories"')

    def test_category_changes_apply_to_all_offers_and_directory_without_economy_changes(self):
        before = LedgerTransaction.objects.count()
        revision = self.offer.updated_at
        self.other.categories.add(BusinessCategory.objects.get(pk="shopping"))
        response = self.client.post(self.edit_url, {"categories": ["food", "entertainment"]})
        self.assertRedirects(response, self.edit_url)
        self.assertSetEqual(set(self.business.categories.values_list("pk", flat=True)), {"food", "entertainment"})
        self.assertSetEqual(set(self.other.categories.values_list("pk", flat=True)), {"shopping"})
        market = self.client.get(reverse("community:market"), {"business_category": "food"})
        self.assertSetEqual({row["offer"].pk for row in market.context["rows"]}, {self.offer.pk, self.second.pk})
        both = self.client.get(reverse("community:market"), {"business_category": "food", "category": "product"})
        self.assertEqual([row["offer"].pk for row in both.context["rows"]], [self.offer.pk])
        directory = self.client.get(reverse("community:business_directory"), {"business_category": "food"})
        self.assertEqual([item.pk for item in directory.context["page_obj"]], [self.business.pk])
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.category, "product")
        self.assertEqual(self.offer.updated_at, revision)
        self.assertEqual(LedgerTransaction.objects.count(), before)
        self.assertRedirects(self.client.post(self.edit_url, {}), self.edit_url)
        self.assertFalse(self.business.categories.exists())
        self.assertFalse(self.client.get(reverse("community:market"), {"business_category": "food"}).context["rows"])

    def test_invalid_key_leaves_categories_untouched(self):
        self.business.categories.add(BusinessCategory.objects.get(pk="food"))
        response = self.client.post(self.edit_url, {"categories": ["shopping", "unknown"]})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(list(self.business.categories.values_list("pk", flat=True)), ["food"])

    def test_non_manager_cannot_read_or_change_and_csrf_required(self):
        self.login(self.cb)
        self.assertEqual(self.client.get(self.manage_url).status_code, 404)
        self.assertEqual(self.client.get(self.edit_url).status_code, 404)
        self.assertEqual(self.client.post(self.edit_url, {"categories": ["food"]}).status_code, 404)
        self.assertFalse(self.business.categories.exists())
        protected = Client(enforce_csrf_checks=True)
        self.login(self.ca, protected)
        self.assertEqual(protected.post(self.edit_url, {"categories": ["food"]}).status_code, 403)
        self.assertFalse(self.business.categories.exists())
