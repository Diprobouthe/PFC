from datetime import timedelta

from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from billboard.models import BillboardEntry
from courts.models import Court, CourtComplex
from friendly_games.court_utils import resolve_court_assignment
from friendly_games.models import FriendlyGame, PlayerCodename
from friendly_games.venue_utils import FriendlyVenueError, get_allowed_friendly_complexes
from teams.models import Player, Team


class FriendlyVenuePolicyTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.team = Team.objects.create(name='Venue Policy Team')
        self.creator = Player.objects.create(name='Venue Creator', team=self.team)
        self.codename = PlayerCodename.objects.create(player=self.creator, codename='VENU01')

        self.ioannina = CourtComplex.objects.create(
            name='Ioannina Courts',
            description='',
            latitude='39.665000',
            longitude='20.853000',
        )
        self.pedion_areos = CourtComplex.objects.create(
            name='Pedion Areos Courts',
            description='',
            latitude='37.992000',
            longitude='23.734000',
        )
        self.virtual = CourtComplex.objects.create(
            name='Non-geolocated Courts',
            description='',
        )
        self.ioannina_court = Court.objects.create(number=701)
        self.pedion_areos_court = Court.objects.create(number=702)
        self.virtual_court = Court.objects.create(number=703)
        self.ioannina.courts.add(self.ioannina_court)
        self.pedion_areos.courts.add(self.pedion_areos_court)
        self.virtual.courts.add(self.virtual_court)

    def _login_creator(self):
        session = self.client.session
        session['player_codename'] = self.codename.codename
        session['session_active'] = True
        session.save()

    def _creator_request(self):
        request = self.factory.get('/')
        SessionMiddleware(lambda req: None).process_request(request)
        request.session['player_codename'] = self.codename.codename
        request.session['session_active'] = True
        request.session.save()
        return request

    def _manual_gps_presence_at_ioannina(self, source=BillboardEntry.PRESENCE_SOURCE_MANUAL):
        return BillboardEntry.objects.create(
            codename=self.codename.codename,
            action_type='AT_COURTS',
            court_complex=self.ioannina,
            presence_source=source,
            is_active=True,
            created_at=timezone.now(),
        )

    def test_creator_without_current_gps_presence_can_use_only_virtual_complex(self):
        self._login_creator()

        allowed = get_allowed_friendly_complexes(self._creator_request())

        self.assertEqual([complex.pk for complex in allowed], [self.virtual.pk])

    def test_creator_with_manual_gps_presence_can_use_exact_physical_and_virtual_complexes(self):
        self._login_creator()
        self._manual_gps_presence_at_ioannina()

        allowed = get_allowed_friendly_complexes(self._creator_request())

        self.assertEqual(
            {complex.pk for complex in allowed},
            {self.ioannina.pk, self.virtual.pk},
        )
        self.assertNotIn(self.pedion_areos.pk, {complex.pk for complex in allowed})

    def test_allowed_venues_query_count_does_not_grow_with_remote_catalogue(self):
        self._manual_gps_presence_at_ioannina()
        request = self._creator_request()
        with self.assertNumQueries(2):
            self.assertEqual([c.pk for c in get_allowed_friendly_complexes(request)],
                             [self.ioannina.pk, self.virtual.pk])
        CourtComplex.objects.bulk_create([
            CourtComplex(name=f"Remote court {i}", latitude=45, longitude=10)
            for i in range(500)
        ])
        with self.assertNumQueries(2):
            self.assertEqual([c.pk for c in get_allowed_friendly_complexes(request)],
                             [self.ioannina.pk, self.virtual.pk])

    def test_active_friendly_presence_authorizes_physical_venue(self):
        self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_FRIENDLY)
        allowed = get_allowed_friendly_complexes(self._creator_request())
        self.assertEqual([c.pk for c in allowed], [self.ioannina.pk, self.virtual.pk])

    def test_active_match_presence_authorizes_physical_venue(self):
        self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_MATCH)
        allowed = get_allowed_friendly_complexes(self._creator_request())
        self.assertEqual([c.pk for c in allowed], [self.ioannina.pk, self.virtual.pk])

    def test_unexpired_post_game_presence_authorizes_physical_venue(self):
        entry = self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_POST_GAME)
        entry.expires_at = timezone.now() + timedelta(minutes=30)
        entry.save(update_fields=['expires_at'])
        allowed = get_allowed_friendly_complexes(self._creator_request())
        self.assertEqual([c.pk for c in allowed], [self.ioannina.pk, self.virtual.pk])

    def test_expired_post_game_presence_does_not_authorize_physical_venue(self):
        entry = self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_POST_GAME)
        entry.expires_at = timezone.now() - timedelta(seconds=1)
        entry.save(update_fields=['expires_at'])
        allowed = get_allowed_friendly_complexes(self._creator_request())
        self.assertEqual([c.pk for c in allowed], [self.virtual.pk])

    def test_inactive_game_presence_does_not_authorize_physical_venue(self):
        entry = self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_FRIENDLY)
        entry.is_active = False
        entry.save(update_fields=['is_active'])
        allowed = get_allowed_friendly_complexes(self._creator_request())
        self.assertEqual([c.pk for c in allowed], [self.virtual.pk])

    def test_stale_game_presence_does_not_authorize_physical_venue(self):
        entry = self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_MATCH)
        BillboardEntry.objects.filter(pk=entry.pk).update(
            created_at=timezone.now() - timedelta(hours=7)
        )
        allowed = get_allowed_friendly_complexes(self._creator_request())
        self.assertEqual([c.pk for c in allowed], [self.virtual.pk])

    def test_post_game_presence_does_not_authorize_other_physical_complex(self):
        entry = self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_POST_GAME)
        entry.expires_at = timezone.now() + timedelta(minutes=30)
        entry.save(update_fields=['expires_at'])
        allowed = get_allowed_friendly_complexes(self._creator_request())
        self.assertNotIn(self.pedion_areos.pk, [c.pk for c in allowed])

    def test_post_game_presence_without_expiry_is_not_authorized(self):
        self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_POST_GAME)
        allowed = get_allowed_friendly_complexes(self._creator_request())
        self.assertEqual([c.pk for c in allowed], [self.virtual.pk])

    def test_explicit_court_from_other_complex_is_rejected_not_used_as_override(self):
        self._login_creator()
        self._manual_gps_presence_at_ioannina()
        request = self._creator_request()
        allowed = get_allowed_friendly_complexes(request)

        with self.assertRaises(FriendlyVenueError):
            resolve_court_assignment(
                request,
                allowed_complexes=allowed,
                complex_id=self.ioannina.pk,
                court_id=self.pedion_areos_court.pk,
            )

    def test_automatic_court_stays_in_selected_permitted_complex(self):
        self._login_creator()
        self._manual_gps_presence_at_ioannina()
        request = self._creator_request()
        allowed = get_allowed_friendly_complexes(request)

        complex, court = resolve_court_assignment(
            request,
            allowed_complexes=allowed,
            complex_id=self.ioannina.pk,
        )

        self.assertEqual(complex.pk, self.ioannina.pk)
        self.assertEqual(court.pk, self.ioannina_court.pk)
        self.assertTrue(complex.courts.filter(pk=court.pk).exists())

    def test_creation_endpoint_rejects_a_physical_complex_without_creator_gps_presence(self):
        self._login_creator()

        response = self.client.post(reverse('friendly_games:create_game'), {
            'game_name': 'Unauthorized Physical Friendly',
            'creator_codename': self.codename.codename,
            'creator_position': 'milieu',
            'setup_mode': 'manual',
            'manual_assignments': '[]',
            'scanned_player_ids': '[]',
            'court_player_ids': '[]',
            'include_creator': '1',
            'court_complex_id': str(self.ioannina.pk),
            'court_id': str(self.ioannina_court.pk),
        }, follow=True)

        self.assertEqual(FriendlyGame.objects.count(), 0)
        self.assertContains(response, 'not permitted for this Friendly Game')

    def test_creation_endpoint_rejects_a_cross_complex_court_submission(self):
        self._login_creator()
        self._manual_gps_presence_at_ioannina()

        response = self.client.post(reverse('friendly_games:create_game'), {
            'game_name': 'Invalid Cross Complex Friendly',
            'creator_codename': self.codename.codename,
            'creator_position': 'milieu',
            'setup_mode': 'manual',
            'manual_assignments': '[]',
            'scanned_player_ids': '[]',
            'court_player_ids': '[]',
            'include_creator': '1',
            'court_complex_id': str(self.ioannina.pk),
            'court_id': str(self.pedion_areos_court.pk),
        }, follow=True)

        self.assertEqual(FriendlyGame.objects.count(), 0)
        self.assertContains(response, 'does not belong to the selected Court Complex')

    def test_creation_form_shows_only_the_creator_physical_and_virtual_complexes(self):
        self._login_creator()
        self._manual_gps_presence_at_ioannina()

        response = self.client.get(reverse('friendly_games:create_game'))

        self.assertContains(response, self.ioannina.name)
        self.assertContains(response, self.virtual.name)
        self.assertNotContains(response, self.pedion_areos.name)
        self.assertContains(response, 'id="virtualCbNotice" class="fgc-feedback" role="status" aria-live="polite" hidden')
        self.assertContains(response, f'value="{self.ioannina.pk}" data-virtual="0"')
        self.assertContains(response, f'value="{self.virtual.pk}" data-virtual="1"')

    def test_virtual_only_creation_form_shows_cb_notice_without_selection(self):
        self._login_creator()
        response = self.client.get(reverse('friendly_games:create_game'))
        self.assertContains(response, 'id="virtualCbNotice" class="fgc-feedback" role="status" aria-live="polite">')
        self.assertContains(response, f'value="{self.virtual.pk}" data-virtual="1" selected')
        self.assertNotContains(response, self.ioannina.name)


    def test_pool_accepts_any_current_physical_presence_only_with_opt_in(self):
        from billboard.presence_prefs import UserPresencePrefs
        from friendly_games.views import _eligible_friendly_court_players
        from friendly_games.models import FriendlyGamePlayer

        # No participant GPS, but a legitimate game-generated presence.
        entry = self._manual_gps_presence_at_ioannina(BillboardEntry.PRESENCE_SOURCE_FRIENDLY)
        self.assertEqual(_eligible_friendly_court_players(self.ioannina), [])
        UserPresencePrefs.objects.update_or_create(
            codename=self.codename.codename, defaults={'available_for_friendly': True})
        self.assertEqual(_eligible_friendly_court_players(self.ioannina), [self.creator])
        self.assertEqual(_eligible_friendly_court_players(self.pedion_areos), [])
        entry.presence_source = BillboardEntry.PRESENCE_SOURCE_MATCH
        entry.save(update_fields=['presence_source'])
        self.assertEqual(_eligible_friendly_court_players(self.ioannina), [self.creator])
        entry.presence_source = BillboardEntry.PRESENCE_SOURCE_POST_GAME
        entry.expires_at = timezone.now() + timedelta(minutes=30)
        entry.save(update_fields=['presence_source', 'expires_at'])
        self.assertEqual(_eligible_friendly_court_players(self.ioannina), [self.creator])
        game = FriendlyGame.objects.create(name='Busy', court_complex=self.ioannina)
        FriendlyGamePlayer.objects.create(game=game, player=self.creator,
            team='BLACK', position='milieu')
        FriendlyGame.objects.filter(pk=game.pk).update(status='ACTIVE', started_at=timezone.now())
        self.assertEqual(_eligible_friendly_court_players(self.ioannina), [])
        FriendlyGame.objects.filter(pk=game.pk).update(status='CANCELLED')
        self.assertEqual(_eligible_friendly_court_players(self.ioannina), [self.creator])
        BillboardEntry.objects.filter(pk=entry.pk).update(is_active=False)
        self.assertEqual(_eligible_friendly_court_players(self.ioannina), [])
        BillboardEntry.objects.filter(pk=entry.pk).update(is_active=True)
        UserPresencePrefs.objects.filter(codename=self.codename.codename).update(
            available_for_friendly=False)
        self.assertEqual(_eligible_friendly_court_players(self.ioannina), [])

    def test_pool_creator_gps_required_and_bound_to_session_venue(self):
        import json
        from billboard.presence_prefs import UserPresencePrefs
        from friendly_games.views import (COURT_POOL_PROOF_SESSION_KEY,
            _has_recent_court_pool_proof)
        self._login_creator()
        self._manual_gps_presence_at_ioannina()
        participant = Player.objects.create(name='Pool participant', team=self.team)
        code = PlayerCodename.objects.create(player=participant, codename='POOL01')
        BillboardEntry.objects.create(codename=code.codename, action_type='AT_COURTS',
            court_complex=self.ioannina, presence_source=BillboardEntry.PRESENCE_SOURCE_FRIENDLY)
        UserPresencePrefs.objects.update_or_create(codename=code.codename,
            defaults={'available_for_friendly': True})
        url = reverse('friendly_games:available_court_players_api')
        self.assertEqual(self.client.post(url, {
            'court_complex_id': self.ioannina.pk}).status_code, 400)
        self.assertEqual(self.client.post(url, {
            'court_complex_id': self.ioannina.pk, 'latitude': '0',
            'longitude': '0', 'accuracy': '10'}).status_code, 403)
        data = {
            'game_name': 'Pool GPS gate', 'creator_codename': self.codename.codename,
            'creator_position': 'milieu', 'setup_mode': 'manual',
            'manual_assignments': json.dumps([{'id': participant.pk, 'team': 'WHITE'}]),
            'scanned_player_ids': '[]', 'court_player_ids': json.dumps([participant.pk]),
            'include_creator': '1', 'court_complex_id': str(self.ioannina.pk),
            'court_id': str(self.ioannina_court.pk),
        }
        response = self.client.post(reverse('friendly_games:create_game'), data, follow=True)
        self.assertEqual(FriendlyGame.objects.count(), 0)
        self.assertContains(response, 'Verify your location again')
        response = self.client.post(url, {'court_complex_id': self.ioannina.pk,
            'latitude': str(self.ioannina.latitude), 'longitude': str(self.ioannina.longitude),
            'accuracy': '10'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([p['id'] for p in response.json()['players']], [participant.pk])
        request = self._creator_request()
        request.session[COURT_POOL_PROOF_SESSION_KEY] = self.client.session[COURT_POOL_PROOF_SESSION_KEY]
        self.assertTrue(_has_recent_court_pool_proof(request, self.codename.codename, self.ioannina.pk))
        self.assertFalse(_has_recent_court_pool_proof(request, self.codename.codename, self.pedion_areos.pk))
        self.assertFalse(_has_recent_court_pool_proof(request, code.codename, self.ioannina.pk))
        proof = dict(request.session[COURT_POOL_PROOF_SESSION_KEY])
        proof['issued_at'] -= 901
        request.session[COURT_POOL_PROOF_SESSION_KEY] = proof
        self.assertFalse(_has_recent_court_pool_proof(request, self.codename.codename, self.ioannina.pk))
        # Consent is rechecked at submission, not only when listing players.
        UserPresencePrefs.objects.filter(codename=code.codename).update(available_for_friendly=False)
        self.client.post(reverse('friendly_games:create_game'), data)
        self.assertEqual(FriendlyGame.objects.count(), 0)
        UserPresencePrefs.objects.filter(codename=code.codename).update(available_for_friendly=True)
        response = self.client.post(reverse('friendly_games:create_game'), data)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(FriendlyGame.objects.filter(name='Pool GPS gate', players__player=participant).exists())
