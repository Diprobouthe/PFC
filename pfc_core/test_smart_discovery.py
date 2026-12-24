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
            discovery.assert_called_once_with(request)
            discovery.reset_mock()
            resolve_next_url(request)
            discovery.assert_not_called()
            nearby.return_value = {"priority": 62, "url": "/friendly-games/join/?match_number=123"}
            response = resolve_decision_url(request)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Location"], nearby.return_value["url"])
            discovery.assert_not_called()
