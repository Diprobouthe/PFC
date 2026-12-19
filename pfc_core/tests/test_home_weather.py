from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from pfc_core import views


class HomeWeatherTests(TestCase):
    """Home weather is supplementary and must never block document rendering."""

    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    @patch('pfc_core.views.requests.get')
    def test_home_renders_without_calling_open_meteo(self, weather_get):
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('weather_data', response.context)
        weather_get.assert_not_called()
        self.assertContains(response, 'id="homeWeather"')

    @patch('pfc_core.views.requests.get')
    def test_weather_endpoint_caches_successful_open_meteo_response(self, weather_get):
        upstream = Mock()
        upstream.raise_for_status.return_value = None
        upstream.json.return_value = {
            'current': {
                'temperature_2m': 24.6,
                'weather_code': 2,
                'wind_speed_10m': 6.2,
            }
        }
        weather_get.return_value = upstream

        first = self.client.get(reverse('home_weather'))
        second = self.client.get(reverse('home_weather'))

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['weather']['temperature'], 25)
        self.assertFalse(first.json()['stale'])
        self.assertEqual(second.json()['weather'], first.json()['weather'])
        weather_get.assert_called_once()

    @patch('pfc_core.views.requests.get')
    def test_weather_endpoint_returns_last_success_when_refresh_fails(self, weather_get):
        last_success = {
            'temperature': 21,
            'description': 'Clear sky',
            'icon': '☀️',
            'wind_speed': 4,
            'updated_at': '2026-09-18T08:00:00+00:00',
        }
        cache.set(
            views.HOME_WEATHER_LAST_SUCCESS_CACHE_KEY,
            last_success,
            timeout=views.HOME_WEATHER_LAST_SUCCESS_SECONDS,
        )
        weather_get.side_effect = views.requests.RequestException('upstream unavailable')

        response = self.client.get(reverse('home_weather'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['weather'], last_success)
        self.assertTrue(response.json()['stale'])
        weather_get.assert_called_once()

    @patch('pfc_core.views.requests.get')
    def test_weather_refresh_lock_avoids_duplicate_upstream_request(self, weather_get):
        last_success = {
            'temperature': 20,
            'description': 'Overcast',
            'icon': '☁️',
            'wind_speed': 3,
            'updated_at': '2026-09-18T07:00:00+00:00',
        }
        cache.set(
            views.HOME_WEATHER_LAST_SUCCESS_CACHE_KEY,
            last_success,
            timeout=views.HOME_WEATHER_LAST_SUCCESS_SECONDS,
        )
        cache.add(
            views.HOME_WEATHER_REFRESH_LOCK_KEY,
            True,
            timeout=views.HOME_WEATHER_REFRESH_LOCK_SECONDS,
        )

        response = self.client.get(reverse('home_weather'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['weather'], last_success)
        self.assertTrue(response.json()['stale'])
        weather_get.assert_not_called()

    def test_home_presence_label_greek(self):
        from django.utils.translation import override
        with override("el"):
            from django.utils.translation import gettext
            self.assertEqual(gettext("I'm Coming / I'm Here"), "Έρχομαι / Είμαι εδώ")


    def test_home_prompt_only_for_signed_in_player_without_current_presence(self):
        from billboard.models import BillboardEntry
        from billboard.presence_prefs import UserPresencePrefs
        from courts.models import CourtComplex
        from friendly_games.models import PlayerCodename
        from teams.models import Player, Team

        court = CourtComplex.objects.create(name="Lab Complex", description="",
            latitude="37.992000", longitude="23.734000")
        virtual = CourtComplex.objects.create(name="Virtual", description="")
        player = Player.objects.create(name="Home player", team=Team.objects.create(name="Home team"))
        code = PlayerCodename.objects.create(player=player, codename="HOME01")
        self.assertNotContains(self.client.get(reverse("home")), 'id="homePresencePrompt"')
        session = self.client.session
        session["player_codename"] = code.codename
        session["session_active"] = True
        session.save()
        UserPresencePrefs.objects.create(codename=code.codename, last_anonymous_choice=True)
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'id="homePresencePrompt"')
        config = response.context["home_presence_prompt"]
        self.assertTrue(config["eligible"])
        self.assertNotIn("courts", config)
        self.assertContains(response, 'id="homePresenceOptIn"')
        self.assertContains(response, '<details id="homePresenceConsentDetails"')
        self.assertNotContains(response, '<details open id="homePresenceConsentDetails"')
        self.assertContains(response, "Your precise location is sent only when you check in.")
        self.assertNotContains(response, "Lab Complex")
        self.assertFalse(config["show_name"])
        self.assertFalse(BillboardEntry.objects.exists())
        entry = BillboardEntry.objects.create(codename=code.codename,
            court_complex=court, action_type="AT_COURTS")
        active = self.client.get(reverse("home"))
        self.assertNotContains(active, 'id="homePresencePrompt"')
        self.assertContains(active, 'id="homePresenceOptIn"')
        self.assertFalse(active.context["home_presence_prompt"]["eligible"])
        BillboardEntry.objects.filter(pk=entry.pk).update(is_active=False)
        self.assertContains(self.client.get(reverse("home")), 'id="homePresencePrompt"')

    def test_home_court_actions_for_guest_and_signed_in_player(self):
        from billboard.models import BillboardEntry
        from friendly_games.models import PlayerCodename
        from teams.models import Player, Team

        def check_card(response, here_url, signed_in):
            self.assertEqual(response.status_code, 200)
            card = response.content.decode().split('class="home-card home-card-courts"', 1)[1].split("</section>", 1)[0]
            self.assertIn(f'href="{reverse("billboard:list")}" class="home-court-summary"', card)
            summary = card.split('class="home-court-summary"', 1)[1].split("</a>", 1)[0]
            self.assertIn('id="homeWeather"', summary)
            if signed_in:
                self.assertIn('id="btn-im-here" onclick="oneTapHere()"', card)
                self.assertNotIn('?action=here', card)
            else:
                self.assertIn(f'href="{here_url}" class="home-coming-btn"', card)
            nearby = response.content.decode().split('class="home-nearby-section"', 1)[1].split("</section>", 1)[0]
            self.assertIn(f'href="{reverse("nearby_courts")}?locate=1" class="home-nearby-btn"', nearby)
            self.assertIn(f'href="{reverse("community:nearby_businesses")}?locate=1" class="home-nearby-btn"', nearby)
            self.assertIn("fas fa-map-marker-alt", nearby)
            self.assertIn("fas fa-store", nearby)
            self.assertNotIn("home-nearby-btn", card)
            self.assertContains(response, reverse("community:nearby_businesses") + "?locate=1", count=1)
            self.assertIn("fas fa-map-marker-alt", card)
            self.assertNotIn("?action=going", card)
            self.assertEqual('id="btn-im-here"' in card, signed_in)
            self.assertContains(response, reverse("nearby_courts") + "?locate=1", count=1)
            self.assertFalse(BillboardEntry.objects.exists())

        check_card(self.client.get(reverse("home")), reverse("player_auth:login"), False)
        player = Player.objects.create(name="Quick check-in player", team=Team.objects.create(name="Quick check-in team"))
        code = PlayerCodename.objects.create(player=player, codename="QHERE1")
        session = self.client.session
        session["player_codename"] = code.codename
        session["session_active"] = True
        session.save()
        from courts.models import CourtComplex
        from billboard.presence_prefs import UserPresencePrefs
        CourtComplex.objects.create(name="GPS fixture", latitude=37.99, longitude=23.73)
        UserPresencePrefs.objects.update_or_create(codename=code.codename, defaults={"last_anonymous_choice": True})
        home = self.client.get(reverse("home"))
        check_card(home, None, True)
        self.assertFalse(home.context["home_here_show_name"])
        self.assertTrue(home.context["home_here_available"])
        self.assertContains(home, "function oneTapHere()", count=1)
        billboard = self.client.get(reverse("billboard:list"))
        self.assertContains(billboard, 'id="btn-im-here" onclick="oneTapHere()"')
        self.assertContains(billboard, "function oneTapHere()", count=1)
        # Merely opening the check-in URL never creates server-side presence.
        self.assertEqual(self.client.get(reverse("billboard:list") + "?action=here").status_code, 200)
        self.assertFalse(BillboardEntry.objects.exists())


class HomeQueryRegressionTests(TestCase):
    def test_aggregate_preserves_per_court_distinct_counts_in_one_query(self):
        from datetime import timedelta
        from django.utils import timezone
        from billboard.analytics_utils import get_current_occupancy, get_total_current_occupancy
        from billboard.models import BillboardEntry
        from courts.models import CourtComplex

        a = CourtComplex.objects.create(name="Aggregate A")
        b = CourtComplex.objects.create(name="Aggregate B")
        empty = CourtComplex.objects.create(name="Aggregate Empty")
        BillboardEntry.objects.bulk_create([
            BillboardEntry(codename="AGG001", action_type="AT_COURTS", court_complex=a),
            BillboardEntry(codename="AGG001", action_type="AT_COURTS", court_complex=a),
            BillboardEntry(codename="AGG001", action_type="AT_COURTS", court_complex=b),
            BillboardEntry(codename="AGG002", action_type="AT_COURTS", court_complex=b),
            BillboardEntry(codename="AGG003", action_type="AT_COURTS", court_complex=b, is_active=False),
            BillboardEntry(codename="AGG004", action_type="AT_COURTS", court_complex=a,
                           expires_at=timezone.now()-timedelta(minutes=1)),
        ])
        expected = sum(get_current_occupancy(c) for c in (a, b, empty))
        self.assertEqual(expected, 3)
        with self.assertNumQueries(1):
            actual = get_total_current_occupancy()
        self.assertEqual(actual, expected)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["currently_at_courts"], expected)

    def test_signed_in_home_reuses_identity_and_presence_preferences(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from billboard.presence_prefs import UserPresencePrefs
        from courts.models import CourtComplex
        from friendly_games.models import PlayerCodename
        from teams.models import Player, Team

        court = CourtComplex.objects.create(name="Preferred GPS court", latitude=37.99, longitude=23.73)
        player = Player.objects.create(name="Query fixture", team=Team.objects.create(name="Query team"))
        code = PlayerCodename.objects.create(player=player, codename="QPERF1")
        session = self.client.session
        session["player_codename"] = code.codename
        session["session_active"] = True
        session.save()
        UserPresencePrefs.objects.create(codename=code.codename, last_court_complex=court,
                                         last_anonymous_choice=True)
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["logged_in_player"].pk, player.pk)
        self.assertEqual(response.context["home_court_complex"].pk, court.pk)
        self.assertFalse(response.context["home_here_show_name"])
        self.assertFalse(response.context["home_presence_prompt"]["show_name"])
        self.assertTrue(response.context["home_here_available"])
        sql = [q["sql"] for q in captured.captured_queries]
        for model in (PlayerCodename, UserPresencePrefs):
            primary_from = 'FROM "' + model._meta.db_table + '"'
            self.assertEqual(sum(primary_from in q for q in sql), 1, model.__name__)
