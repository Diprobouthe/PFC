"""Geographic correctness and candidate-volume regression tests."""
import json
from unittest.mock import patch

from django.test import Client, TestCase
from django.urls import reverse

from community.models import Sponsor
from courts.models import CourtComplex
from courts.proximity import (
    resolve_presence_venue, assess_court_proximity, VERIFICATION_AMBIGUOUS,
)
from pfc_core.geography import (
    DISCOVERY_LIMIT, distance_metres, geographic_candidates,
)


def court(name, lat, lon, **kwargs):
    return CourtComplex.objects.create(
        name=name, latitude=lat, longitude=lon, description="", **kwargs,
    )


class GeographicScaleTests(TestCase):
    def search(self, name="nearby_courts_search", *, lat=37.98, lon=23.72, radius=5):
        return self.client.post(reverse(name), json.dumps({
            "latitude": lat, "longitude": lon, "radius": radius,
        }), content_type="application/json")

    def test_checkin_and_accuracy_overlap_only_calculate_local_candidates(self):
        local = court("Local", 37.98, 23.72)
        remote = [CourtComplex(name=f"Remote {i}", latitude=48 + (i % 5),
                                longitude=2 + (i % 20), discoverable=True)
                  for i in range(10000)]
        CourtComplex.objects.bulk_create(remote, batch_size=1000)
        with patch("courts.proximity.distance_metres", wraps=distance_metres) as distance:
            with self.assertNumQueries(1):
                selected, assessment = resolve_presence_venue(latitude=37.98, longitude=23.72)
            self.assertEqual(selected.pk, local.pk)
            self.assertTrue(assessment.allowed)
            self.assertEqual(distance.call_count, 1)
        with patch("courts.proximity.distance_metres", wraps=distance_metres) as distance:
            with self.assertNumQueries(1):
                assessment = assess_court_proximity(
                    latitude=37.9825, longitude=23.72, selected_complex=local,
                    reported_accuracy=100,
                )
            self.assertTrue(assessment.allowed)
            self.assertEqual(distance.call_count, 2)
        local.discoverable = True
        local.save(update_fields=["discoverable"])
        response = self.search()
        self.assertEqual([v["id"] for v in response.json()["venues"]], [local.pk])
        self.assertFalse(response.json()["truncated"])
        self.assertNotContains(self.client.get(reverse("nearby_courts")), "Remote 9999")
        self.assertLess(len(response.content), 1000)

    def test_catalogue_only_venues_remain_discoverable_but_are_not_gps_candidates(self):
        local = court("Operational", 37.98, 23.72, discoverable=True)
        imported = court("Catalogue only", 37.98, 23.72, discoverable=True,
                         operational_enabled=False, community_rewards_enabled=False)
        self.assertEqual({v["id"] for v in self.search().json()["venues"]}, {local.pk, imported.pk})
        selected, assessment = resolve_presence_venue(latitude=37.98, longitude=23.72)
        self.assertEqual(selected.pk, local.pk)
        self.assertTrue(assessment.allowed)
        self.assertEqual(assessment.overlapping_complexes, (local,))

    def test_dateline_poles_and_exact_distance(self):
        west = court("West", 0, -179.9995)
        east = court("East", 0, 179.9995)
        pole = court("Polar", 89.9995, 120)
        selected, assessment = resolve_presence_venue(latitude=0, longitude=180)
        self.assertIsNone(selected)
        self.assertEqual(assessment.outcome, VERIFICATION_AMBIGUOUS)
        self.assertEqual({v.pk for v in assessment.overlapping_complexes}, {west.pk, east.pk})
        selected, assessment = resolve_presence_venue(latitude=90, longitude=-120)
        self.assertEqual(selected.pk, pole.pk)
        corner = court("Box corner", 0.0017, 0.0017)
        self.assertIn(corner, geographic_candidates(CourtComplex.objects.all(), 0, 0, 200))
        self.assertEqual(resolve_presence_venue(latitude=0, longitude=0), (None, None))
        self.assertTrue(distance_metres(0, 0, 0, 180) > 20_000_000)

    def test_public_discovery_uses_same_geography_for_businesses(self):
        business = Sponsor.objects.create(name="Local partner", public_address="Public",
            discoverable=True, latitude=37.98, longitude=23.72)
        before = self.search("community:nearby_businesses_search")
        Sponsor.objects.bulk_create([
            Sponsor(name=f"Remote partner {i}", public_address="Public",
                    discoverable=True, latitude=50, longitude=2)
            for i in range(10000)
        ], batch_size=1000)
        response = self.search("community:nearby_businesses_search")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([v["id"] for v in response.json()["venues"]], [business.pk])
        self.assertEqual(before.json(), response.json())
        self.assertEqual(len(before.content), len(response.content))
        self.assertNotContains(self.client.get(reverse("community:nearby_businesses")), business.name)
        directory = self.client.get(reverse("community:business_directory"))
        self.assertEqual(len(directory.context["page_obj"]), 50)
        self.assertTrue(directory.context["page_obj"].has_next())

    def test_nearest_outside_and_dateline_discovery(self):
        nearest = court("Nearest across date line", 0, -179.90, discoverable=True)
        court("Much farther", 0, 178, discoverable=True)
        response = self.search(lat=0, lon=180)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([v["id"] for v in response.json()["venues"]], [nearest.pk])

    def test_empty_and_dense_catalogues_are_bounded(self):
        self.assertEqual(self.search().json()["venues"], [])
        CourtComplex.objects.bulk_create([
            CourtComplex(name=f"Dense {i}", latitude=37.98, longitude=23.72,
                         discoverable=True) for i in range(DISCOVERY_LIMIT + 10)
        ])
        result = self.search().json()
        self.assertEqual(len(result["venues"]), DISCOVERY_LIMIT)
        self.assertTrue(result["truncated"])

    def test_invalid_coarse_request_and_csrf(self):
        for lat, lon, radius in [(91, 23, 5), (37.9831, 23.72, 5), (0, 0, 999)]:
            self.assertEqual(self.search(lat=lat, lon=lon, radius=radius).status_code, 400)
        url = reverse("nearby_courts_search")
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(Client(enforce_csrf_checks=True).post(
            url, '{}', content_type="application/json").status_code, 403)
