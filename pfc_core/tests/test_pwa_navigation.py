from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, RequestFactory
from django.urls import reverse, resolve
from django.utils import timezone

from pfc_core.pwa_navigation import navigation_context


class PWANavigationPolicyTests(SimpleTestCase):
    def context(self, name, args=None, player=None):
        request = RequestFactory().get(reverse(name, args=args))
        request.resolver_match = resolve(request.path)
        return navigation_context(request, player)

    def test_browsing_routes_and_action_routes_are_separate(self):
        for name in ("home", "billboard:list", "my_matches_list", "community:wallet", "live_scores_list", "practice:practice_home", "practice:session_history", "invites:hub"):
            self.assertTrue(self.context(name)["pwa_nav_section"])
        for name, args in (
            ("match_activate", [1, 1]), ("match_submit_result", [1, 1]),
            ("match_validate_result", [1, 1]), ("scoreboard_detail", [1]),
            ("friendly_games:create_game", None), ("friendly_games:join_game", None),
            ("friendly_games:game_detail", [1]), ("tournament_register_melee", [1]),
            ("practice:shooting_practice", None), ("practice:pointing_practice", None),
            ("vs_sub_game_detail", [1]),
        ):
            self.assertEqual(self.context(name, args), {}, name)

    def test_business_routes_use_contextual_navigation(self):
        for name, args in (
            ("community:nearby_businesses", None),
            ("community:business_directory", None),
            ("community:business_detail", [1]),
        ):
            context = self.context(name, args)
            self.assertEqual(context["pwa_nav_section"], "business")
            self.assertFalse(context["pwa_nav_wallet"])
        self.assertEqual(self.context("home")["pwa_nav_section"], "home")

    def test_special_builders_have_no_bottom_bar(self):
        for param in ("task", "purchase"):
            request = RequestFactory().get(reverse("invites:hub"), {param: "1"})
            request.resolver_match = resolve(request.path)
            self.assertEqual(navigation_context(request, None), {})

    @patch("community.integration.pilot_config")
    def test_wallet_uses_existing_eligibility(self, pilot):
        player = SimpleNamespace(pk=17)
        now = timezone.now()
        pilot.return_value = ({17}, now - timedelta(days=1), timezone.get_current_timezone())
        self.assertTrue(self.context("home", player=player)["pwa_nav_wallet"])
        pilot.assert_called_once_with(player_id=17)
        self.assertFalse(self.context("home", player=SimpleNamespace(pk=18))["pwa_nav_wallet"])
        self.assertFalse(self.context("home")["pwa_nav_wallet"])
        pilot.return_value = None
        self.assertFalse(self.context("home", player=player)["pwa_nav_wallet"])


class PWANavigationRenderingTests(TestCase):
    def test_guest_navigation_and_footer(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'class="pfc-bottom-nav pfc-bottom-nav-no-wallet"')
        self.assertContains(response, 'class="footer pfc-site-footer"')
        self.assertContains(response, reverse("pfc_public_docs_root"))
        self.assertContains(response, "Discover PFC")
        header = response.content.decode().split('id="navbarNav"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('id="pfc-discover-link"', header)
        self.assertIn(reverse("pfc_public_docs_root"), header)
        for name in ("tournament_list", "match_list", "team_list", "court_complex_list", "player_leaderboard"):
            self.assertNotIn('href="' + reverse(name) + '"', header)
            self.assertContains(response, 'href="' + reverse(name) + '"')
        self.assertIn(reverse("live_scores_list"), header)

        nav = response.content.decode().split('class="pfc-bottom-nav', 1)[1].split('</nav>', 1)[0]
        self.assertIn(reverse("practice:practice_home"), nav)
        self.assertIn(reverse("friendly_games:create_game"), nav)
        self.assertIn(reverse("invites:hub"), nav)
        self.assertNotIn(reverse("community:wallet"), nav)
        self.assertNotIn(reverse("team_list"), nav)
        self.assertNotContains(response, 'id="qrScanModal"')
        self.assertNotContains(response, 'data-pfc-player-scan data-feedback="pfc-nav-scan-feedback"')

    def test_non_home_keeps_pwa_destinations_and_discover(self):
        response = self.client.get(reverse("tournament_list"))
        header = response.content.decode().split('id="navbarNav"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('id="pfc-discover-link"', header)
        for name in ("tournament_list", "match_list", "team_list", "court_complex_list", "player_leaderboard"):
            self.assertIn('href="' + reverse(name) + '"', header)


    @patch("community.integration.pilot_config")
    def test_player_home_and_billboard_share_one_scanner(self, pilot):
        from friendly_games.models import PlayerCodename
        from teams.models import Player, Team

        player = Player.objects.create(name="PWA player", team=Team.objects.create(name="PWA team"))
        code = PlayerCodename.objects.create(player=player, codename="PWANAV")
        session = self.client.session
        session["player_codename"] = code.codename
        session["session_active"] = True
        session.save()
        pilot.return_value = ({player.pk}, timezone.now() - timedelta(days=1), timezone.get_current_timezone())
        for name in ("home", "billboard:list", "my_matches_list", "practice:practice_home", "invites:hub"):
            response = self.client.get(reverse(name))
            self.assertContains(response, 'class="pfc-bottom-nav"')
            nav = response.content.decode().split('class="pfc-bottom-nav"', 1)[1].split('</nav>', 1)[0]
            self.assertLess(nav.index(reverse("practice:practice_home")), nav.index(reverse("friendly_games:create_game")))
            self.assertLess(nav.index(reverse("friendly_games:create_game")), nav.index("data-pfc-player-scan"))
            self.assertEqual(nav.count(reverse("friendly_games:create_game")), 1)
            self.assertLess(nav.index("data-pfc-player-scan"), nav.index(reverse("invites:hub")))
            self.assertLess(nav.index(reverse("invites:hub")), nav.index(reverse("community:wallet")))
            self.assertNotIn(reverse("my_matches_list"), nav)
            self.assertNotIn(reverse("billboard:list"), nav)
            self.assertContains(response, 'id="pfc-smart-cta"', count=1)
            self.assertContains(response, 'id="pfc-bottom-invite-badge"', count=1)
            self.assertContains(response, 'id="qrScanModal"', count=1)
            self.assertContains(response, 'window.QR_RESOLVE_URL =', count=1)
            self.assertContains(response, 'href="' + reverse("community:wallet") + '"')
            self.assertContains(response, 'data-pfc-player-scan data-feedback="pfc-nav-scan-feedback"')
            self.assertContains(response, reverse("pfc_qr_next_action"))
        self.assertContains(self.client.get(reverse("home")), 'id="homeQrActionBtn"')
        self.assertContains(self.client.get(reverse("home")), '<script src="https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js"></script>', count=1)
        self.assertNotContains(self.client.get(reverse("billboard:list")), '<script src="https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js"></script>')


class ScopedWalletEligibilityTests(TestCase):
    def test_historical_navigation_checks_only_requested_player(self):
        from django.test import override_settings
        from community.integration import pilot_config
        from teams.models import Player, Team

        team = Team.objects.create(name="Scoped eligibility team")
        player = Player.objects.create(name="Scoped eligibility player", team=team)
        other = Player.objects.create(name="Other eligibility player", team=team)
        policy = SimpleNamespace(effective_at=timezone.now() - timedelta(days=1))
        with override_settings(COMMUNITY_ECONOMY_ENABLED=True, COMMUNITY_HISTORICAL_LAUNCH=True,
                               COMMUNITY_PILOT_TIMEZONE="Europe/Athens"):
            with patch("community.models.RewardPolicy.objects.filter") as policy_filter:
                policy_filter.return_value.first.return_value = policy
                config = pilot_config(player_id=player.pk)
                # The same historical eligibility rules apply, but unrelated
                # players are not materialized into the navigation roster.
                from community.historical_launch import eligible_players
                expected = set(eligible_players(Player).filter(pk=player.pk).values_list("pk", flat=True))
                self.assertEqual(config[0], expected)
                self.assertNotIn(other.pk, config[0])
