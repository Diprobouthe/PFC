from types import SimpleNamespace
from unittest.mock import patch
from django.test import RequestFactory, SimpleTestCase
from .smart_router import resolve_decision_url, resolve_next_url


class SmartDiscoveryRoutingTests(SimpleTestCase):
    def test_only_empty_router_uses_discovery(self):
        request = RequestFactory().get("/my-matches/")
        request.session = {"player_codename": "TEST"}
        with (patch("pfc_core.smart_router._session_player", return_value=SimpleNamespace(pk=1)),
              patch("pfc_core.smart_router._resolve_tournament_matches", return_value=[]),
              patch("pfc_core.smart_router._resolve_friendly_games", return_value=[]),
              patch("pfc_core.smart_router._resolve_active_practice", return_value=None),
              patch("pfc_core.smart_router._resolve_nearby_friendly_games", return_value=None) as nearby,
              patch("pfc_core.smart_discovery.discovery_page") as discovery):
            resolve_decision_url(request)
            discovery.assert_called_once_with(request, codename="TEST", player=SimpleNamespace(pk=1))
            discovery.reset_mock()
            resolve_next_url(request)
            discovery.assert_not_called()
            nearby.return_value = {"priority": 62, "url": "/friendly-games/join/?match_number=123"}
            response = resolve_decision_url(request)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], nearby.return_value["url"])
            discovery.assert_not_called()


from django.test import TestCase
from django.urls import reverse


class SmartDiscoveryEndpointTests(TestCase):
    def test_requires_player(self):
        response = self.client.post(reverse("smart_discovery_search"),
                                    {"latitude": 38, "longitude": 23.7},
                                    content_type="application/json")
        self.assertEqual(response.status_code, 401)

    def test_empty_database_and_coarse_validation(self):
        with patch("pfc_core.smart_discovery._session_player", return_value=1):
            response = self.client.post(reverse("smart_discovery_search"),
                                        {"latitude": 38, "longitude": 23.7},
                                        content_type="application/json")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"ok": True, "businesses": [], "courts": [],
                                               "play_courts": [], "friendlies": [], "tournaments": []})
            response = self.client.post(reverse("smart_discovery_search"),
                                        {"latitude": 38.123456, "longitude": 23.7},
                                        content_type="application/json")
            self.assertEqual(response.status_code, 400)


from django.core.cache import cache
from django.test import override_settings
from .smart_discovery import public_business_list


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "LOCATION": "smart-discovery-cache-test",
}})
class SmartDiscoveryCacheTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_public_list_reused_across_requests(self):
        rows = [{"id": 1, "name": "Public business", "public_address": "Public address"}]
        with patch("pfc_core.smart_discovery._build_public_business_list", return_value=rows) as build:
            self.assertEqual(public_business_list(), rows)
            self.assertEqual(public_business_list(), rows)
            build.assert_called_once()

    def test_empty_list_is_cached(self):
        with patch("pfc_core.smart_discovery._build_public_business_list", return_value=[]) as build:
            self.assertEqual(public_business_list(), [])
            self.assertEqual(public_business_list(), [])
            build.assert_called_once()


    def test_expired_cached_pick_is_not_suggested(self):
        from datetime import timedelta
        from django.utils import timezone
        now = timezone.now()
        rows = [{"id": 1, "pick_expires_at": now + timedelta(seconds=1)},
                {"id": 2, "pick_expires_at": None}]
        with patch("pfc_core.smart_discovery._build_public_business_list", return_value=rows) as build:
            with patch("pfc_core.smart_discovery.timezone.now", return_value=now):
                self.assertEqual(len(public_business_list()), 2)
            with patch("pfc_core.smart_discovery.timezone.now", return_value=now + timedelta(seconds=2)):
                self.assertEqual(public_business_list(), [rows[1]])
            build.assert_called_once()
