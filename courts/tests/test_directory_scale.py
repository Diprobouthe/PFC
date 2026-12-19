"""Public directory rendering must not grow with unrelated catalogue rows."""
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from community.models import Sponsor
from courts.models import Court, CourtComplex, CourtComplexPhoto, CourtComplexRating


class CourtDirectoryTests(TestCase):
    def setUp(self):
        self.url = reverse("court_complex_list")
        self.first = CourtComplex.objects.create(
            name="A000", description="North harbour", public_accessibility=3,
        )
        self.first.courts.add(
            Court.objects.create(number=80101),
            Court.objects.create(number=80102),
        )
        CourtComplexRating.objects.bulk_create([
            CourtComplexRating(court_complex=self.first, codename="REVIEW1", stars=3.5),
            CourtComplexRating(court_complex=self.first, codename="REVIEW2", stars=4),
        ])
        CourtComplexPhoto.objects.create(court_complex=self.first, image="courts/old.jpg")
        self.cover = CourtComplexPhoto.objects.create(
            court_complex=self.first, image="courts/cover.jpg", is_cover=True,
        )
        CourtComplexPhoto.objects.create(court_complex=self.first, image="courts/later.jpg")

    @staticmethod
    def court_selects(queries):
        return [q["sql"] for q in queries if q["sql"].lstrip().upper().startswith("SELECT")
                and '"courts_' in q["sql"]]

    def test_card_data_prepared_once_and_photo_priority(self):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        card = response.context["complexes"][0]
        self.assertEqual(card.directory_cover.pk, self.cover.pk)
        self.assertEqual(len(card.directory_photos), 1)
        self.assertEqual(card.directory_rating_count, 2)
        self.assertAlmostEqual(card.directory_average_rating, 3.75)
        self.assertEqual(card.directory_court_count, 2)
        self.assertEqual(card.directory_stars, ["fas fa-star"] * 3 +
                         ["fas fa-star-half-alt", "far fa-star"])
        self.assertContains(response, "courts/cover.jpg")
        self.assertNotContains(response, "courts/old.jpg")
        self.assertNotContains(response, "courts/later.jpg")
        self.assertContains(response, "(2 reviews)")
        self.assertContains(response, "fa-star-half-alt")
        self.assertEqual(len(self.court_selects(captured.captured_queries)), 5)

    def test_query_count_and_page_size_independent_of_global_catalogue(self):
        CourtComplex.objects.bulk_create([
            CourtComplex(name=f"A{i:03d}", description="Other")
            for i in range(1, 12)
        ])
        with CaptureQueriesContext(connection) as before:
            first = self.client.get(self.url)
        CourtComplex.objects.bulk_create([
            CourtComplex(name=f"ZZ remote venue {i:05d}", description="Remote")
            for i in range(10000)
        ], batch_size=1000)
        with CaptureQueriesContext(connection) as after:
            second = self.client.get(self.url)
        self.assertEqual(second.status_code, 200)
        self.assertEqual([x.pk for x in first.context["complexes"]],
                         [x.pk for x in second.context["complexes"]])
        self.assertEqual(len(second.context["complexes"]), 12)
        self.assertEqual(second.context["page_obj"].paginator.count, 10012)
        self.assertEqual(len(self.court_selects(before.captured_queries)), 5)
        self.assertEqual(len(self.court_selects(after.captured_queries)), 5)
        self.assertTrue(any("LIMIT 12" in q.upper()
                            for q in self.court_selects(after.captured_queries)))
        self.assertNotContains(second, "ZZ remote venue")
        # No-rating/no-photo placeholder stays intact.
        empty_card = second.context["complexes"][1]
        self.assertEqual(empty_card.directory_rating_count, 0)
        self.assertEqual(empty_card.directory_court_count, 0)
        self.assertIsNone(empty_card.directory_cover)
        self.assertEqual(empty_card.directory_stars, ["far fa-star"] * 5)

    def test_name_and_area_search_and_stable_pages(self):
        # Equal names must still resolve deterministically by permanent ID.
        same = CourtComplex.objects.bulk_create([
            CourtComplex(name="Same venue", description="Seaside & old port")
            for _ in range(14)
        ])
        response = self.client.get(self.url, {"q": "Seaside & old port"})
        self.assertEqual([c.pk for c in response.context["complexes"]],
                         [c.pk for c in same[:12]])
        self.assertContains(response, "q=Seaside%20%26%20old%20port&amp;page=2")
        page2 = self.client.get(self.url, {"q": "Seaside & old port", "page": 2})
        self.assertEqual([c.pk for c in page2.context["complexes"]],
                         [c.pk for c in same[12:]])
        self.assertContains(page2, "q=Seaside%20%26%20old%20port&amp;page=1")
        self.assertEqual([c.pk for c in self.client.get(self.url, {"q": "a000"}).context["complexes"]],
                         [self.first.pk])
        empty = self.client.get(self.url, {"q": "not found"})
        self.assertContains(empty, "No results found")
        self.assertFalse(empty.context["complexes"])


class BusinessDirectoryTests(TestCase):
    def test_search_respects_publication_and_retains_pagination(self):
        url = reverse("community:business_directory")
        published = Sponsor.objects.bulk_create([
            Sponsor(name=f"Partner {i:03d}", public_address="Port & district",
                    discoverable=True, is_active=True, latitude=37, longitude=23)
            for i in range(53)
        ])
        for i, kwargs in enumerate(({"discoverable": False}, {"is_active": False}, {"latitude": None})):
            values = dict(name=f"Private matching partner {i}", public_address="Port & district",
                          discoverable=True, is_active=True, latitude=37, longitude=23)
            values.update(kwargs)
            Sponsor.objects.create(**values)
        response = self.client.get(url, {"q": "Port & district"})
        page = response.context["page_obj"]
        self.assertEqual(page.paginator.count, 53)
        self.assertEqual([x.pk for x in page], [x.pk for x in published[:50]])
        self.assertContains(response, "q=Port%20%26%20district&amp;page=2")
        self.assertNotContains(response, "Private matching partner")
        page2 = self.client.get(url, {"q": "Port & district", "page": 2})
        self.assertEqual([x.pk for x in page2.context["page_obj"]],
                         [x.pk for x in published[50:]])
        exact = self.client.get(url, {"q": "partner 001"})
        self.assertEqual([x.pk for x in exact.context["page_obj"]], [published[1].pk])
        self.assertContains(self.client.get(url, {"q": "no match"}), "No results found")
