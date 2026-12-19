import json
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from courts.models import Court, CourtComplex


class NearbyCourtsTests(TestCase):
    def setUp(self):
        self.public = CourtComplex.objects.create(
            name="Public pétanque venue", description="Public",
            latitude=37.98, longitude=23.72, discoverable=True,
        )
        self.public.courts.add(Court.objects.create(number=98901))
        CourtComplex.objects.create(name="Private lab", description="Test",
            latitude=37.98, longitude=23.72)
        CourtComplex.objects.create(name="Virtual", description="Virtual", discoverable=True)
        CourtComplex.objects.create(name="Invalid", description="Invalid",
            latitude=91, longitude=23.72, discoverable=True)

    def test_public_catalogue_only_eligible_venues(self):
        response = self.client.get(reverse("nearby_courts"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.public.name)
        self.assertNotContains(response, 'id="nearby-venue-data"')
        self.assertContains(response, reverse("nearby_courts_search"))
        data = self.client.post(reverse("nearby_courts_search"),
            json.dumps({"latitude": 37.98, "longitude": 23.72, "radius": 25}),
            content_type="application/json")
        self.assertEqual(data.status_code, 200)
        self.assertEqual(data.json()["venues"], [{
            "id": self.public.pk, "name": self.public.name,
            "latitude": 37.98, "longitude": 23.72, "courts": 1,
            "detail_url": reverse("court_complex_detail", args=[self.public.pk]),
        }])
        self.assertFalse(data.json()["truncated"])
        self.assertNotContains(response, "Private lab")
        self.assertNotContains(response, '"latitude": 91')
        self.assertFalse(response.context["auto_locate"])
        self.assertContains(self.client.get(reverse("nearby_courts") + "?locate=1"),
                            'data-auto-locate="true"')
        self.assertContains(response, 'id="r25" value="25" checked')
        self.assertContains(response, 'class="nearby-radius-options"')
        self.assertContains(response, 'for="r25">25</label>')
        self.assertNotContains(response, 'for="r25">25 km</label>')
        html = response.content.decode()
        self.assertLess(html.index('id="nearby-results"'), html.index("Distances are straight-line estimates."))

    def test_opt_out_immediately_hides_venue_without_changing_directory(self):
        self.public.discoverable = False
        self.public.save(update_fields=["discoverable"])
        response = self.client.post(reverse("nearby_courts_search"),
            json.dumps({"latitude": 37.98, "longitude": 23.72, "radius": 25}),
            content_type="application/json")
        self.assertEqual(response.json()["venues"], [])
        self.assertContains(self.client.get(reverse("court_complex_list")), self.public.name)
        self.assertContains(self.client.get(reverse("court_complex_list")), reverse("nearby_courts"))

    def test_home_guest_shortcut(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, reverse("nearby_courts") + "?locate=1")

    def test_greek_catalogue(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "el"
        response = self.client.get(reverse("nearby_courts"))
        self.assertContains(response, "Βρες γήπεδα κοντά μου")
        self.assertContains(response, "Ακτίνα αναζήτησης")
        self.assertContains(response, "Όλες οι εγκαταστάσεις γηπέδων")
