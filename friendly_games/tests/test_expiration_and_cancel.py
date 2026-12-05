"""Regression coverage for Friendly expiry and creator cancellation."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from billboard.models import BillboardEntry
from courts.models import CourtComplex
from friendly_games.expiration import expire_stale_friendly_games
from friendly_games.models import FriendlyGame, PlayerCodename
from teams.models import Player, Team


class FriendlyExpiryAndCancelTests(TestCase):
    def setUp(self):
        team = Team.objects.create(name='Expiry Test Team')
        self.complex = CourtComplex.objects.create(name='Expiry Test Courts')
        self.creator = Player.objects.create(name='Expiry Creator', team=team)
        self.other = Player.objects.create(name='Expiry Other', team=team)
        self.codename = PlayerCodename.objects.create(
            player=self.creator, codename='EXPCR1'
        )
        PlayerCodename.objects.create(player=self.other, codename='EXPOT1')

    def make_game(self, *, status='ACTIVE', age_minutes=0):
        game = FriendlyGame.objects.create(
            name='Expiry Test Friendly', creator_player=self.creator
        )
        started = timezone.now() - timedelta(minutes=age_minutes)
        FriendlyGame.objects.filter(pk=game.pk).update(
            status=status, started_at=started
        )
        game.refresh_from_db()
        return game

    def test_started_game_stays_active_at_149_minutes_even_with_zero_score(self):
        game = self.make_game(age_minutes=149)
        expire_stale_friendly_games()
        game.refresh_from_db()
        self.assertEqual(game.status, 'ACTIVE')

    def test_started_game_expires_after_150_minutes_without_score(self):
        game = self.make_game(age_minutes=151)
        expire_stale_friendly_games()
        game.refresh_from_db()
        self.assertEqual(game.status, 'CANCELLED')

    def test_started_game_expires_after_150_minutes_with_score(self):
        game = self.make_game(age_minutes=151)
        game.black_team_score = 6
        game.white_team_score = 4
        game.save(update_fields=['black_team_score', 'white_team_score'])
        expire_stale_friendly_games()
        game.refresh_from_db()
        self.assertEqual(game.status, 'CANCELLED')

    def test_recent_pending_validation_not_cancelled(self):
        game = self.make_game(status='PENDING_VALIDATION', age_minutes=151)
        expire_stale_friendly_games()
        game.refresh_from_db()
        self.assertEqual(game.status, 'PENDING_VALIDATION')

    def test_expiry_preserves_existing_court_presence(self):
        game = self.make_game(age_minutes=151)
        BillboardEntry.objects.create(
            codename=self.codename.codename, action_type='AT_COURTS',
            presence_source=BillboardEntry.PRESENCE_SOURCE_FRIENDLY,
            game_ref=f'friendly:{game.pk}', is_active=True,
            court_complex=self.complex,
        )
        expire_stale_friendly_games()
        self.assertTrue(BillboardEntry.objects.filter(
            game_ref=f'friendly:{game.pk}', is_active=True
        ).exists())

    def test_creator_can_cancel_active_game(self):
        game = self.make_game()
        session = self.client.session
        session['player_codename'] = self.codename.codename
        session['session_active'] = True
        session.save()
        response = self.client.post(reverse('friendly_games:cancel_game', args=[game.pk]))
        self.assertEqual(response.status_code, 302)
        game.refresh_from_db()
        self.assertEqual(game.status, 'CANCELLED')

    def test_other_player_cannot_cancel(self):
        game = self.make_game()
        session = self.client.session
        session['player_codename'] = 'EXPOT1'
        session['session_active'] = True
        session.save()
        self.client.post(reverse('friendly_games:cancel_game', args=[game.pk]))
        game.refresh_from_db()
        self.assertEqual(game.status, 'ACTIVE')

    def test_get_cannot_cancel(self):
        game = self.make_game()
        self.client.get(reverse('friendly_games:cancel_game', args=[game.pk]))
        game.refresh_from_db()
        self.assertEqual(game.status, 'ACTIVE')

    def test_friendly_activation_reuses_presence_without_writing(self):
        from friendly_games.presence_utils import register_friendly_game_players_at_court
        from friendly_games.models import FriendlyGamePlayer
        game = self.make_game()
        game.court_complex = self.complex
        game.save(update_fields=['court_complex'])
        FriendlyGamePlayer.objects.create(game=game, player=self.creator, team='BLACK', position='milieu')
        now = timezone.now()
        entry = BillboardEntry.objects.create(
            codename=self.codename.codename, action_type='AT_COURTS',
            court_complex=self.complex, is_active=True,
            presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
            expires_at=now + timedelta(minutes=110),
        )
        original_created_at = entry.created_at
        register_friendly_game_players_at_court(game)
        entry.refresh_from_db()
        self.assertEqual(entry.created_at, original_created_at)
        self.assertEqual(BillboardEntry.objects.filter(
            codename=self.codename.codename, court_complex=self.complex,
            action_type='AT_COURTS').count(), 1)

    def test_friendly_activation_refreshes_near_expiry_without_insert(self):
        from friendly_games.presence_utils import register_friendly_game_players_at_court
        from friendly_games.models import FriendlyGamePlayer
        game = self.make_game()
        game.court_complex = self.complex
        game.save(update_fields=['court_complex'])
        FriendlyGamePlayer.objects.create(game=game, player=self.creator, team='BLACK', position='milieu')
        entry = BillboardEntry.objects.create(
            codename=self.codename.codename, action_type='AT_COURTS',
            court_complex=self.complex, is_active=True,
            presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
            expires_at=timezone.now() + timedelta(minutes=25),
        )
        register_friendly_game_players_at_court(game)
        entry.refresh_from_db()
        self.assertGreater(entry.expires_at, timezone.now() + timedelta(minutes=119))
        self.assertEqual(BillboardEntry.objects.filter(
            codename=self.codename.codename, court_complex=self.complex,
            action_type='AT_COURTS').count(), 1)


    def _physical_game_with_expired_checkin(self):
        from friendly_games.models import FriendlyGamePlayer
        self.complex.latitude = '37.992000'
        self.complex.longitude = '23.734000'
        self.complex.save(update_fields=['latitude', 'longitude'])
        now = timezone.now()
        game = self.make_game(age_minutes=87)
        game.court_complex = self.complex
        game.save(update_fields=['court_complex'])
        FriendlyGamePlayer.objects.create(
            game=game, player=self.creator, team='BLACK', position='milieu')
        entry = BillboardEntry.objects.create(
            codename=self.codename.codename, action_type='AT_COURTS',
            court_complex=self.complex, is_active=True, is_anonymous=True,
            presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
        )
        # Ratchata: check-in 49 min before start; old 2h window ended
        # 16 minutes before the 87-minute game finished.
        BillboardEntry.objects.filter(pk=entry.pk).update(
            created_at=now-timedelta(minutes=136),
            expires_at=now-timedelta(minutes=16))
        entry.refresh_from_db()
        return game, entry

    def test_active_friendly_extends_existing_presence_read_only(self):
        from billboard.presence_query import current_court_presence, current_player_court_presence
        from billboard.analytics_utils import _source_aware_occupancy
        from billboard.court_analytics_api import _current_occupancy
        game, entry = self._physical_game_with_expired_checkin()
        original = (entry.created_at, entry.expires_at)
        self.assertEqual(list(current_court_presence(self.complex)), [entry])
        self.assertEqual(list(current_player_court_presence(entry.codename)), [entry])
        self.assertEqual(_source_aware_occupancy(self.complex), 1)
        self.assertEqual(_current_occupancy(BillboardEntry.objects.filter(
            court_complex=self.complex), timezone.now()-timedelta(hours=2)), 1)
        entry.refresh_from_db()
        self.assertEqual((entry.created_at, entry.expires_at), original)
        self.assertTrue(entry.is_anonymous)
        self.assertEqual(BillboardEntry.objects.filter(
            codename=entry.codename, action_type='AT_COURTS').count(), 1)

    def test_completed_friendly_uses_result_time_not_late_validation(self):
        from billboard.presence_query import current_court_presence
        from friendly_games.models import FriendlyGameResult
        game, entry = self._physical_game_with_expired_checkin()
        result = FriendlyGameResult.objects.create(game=game, submitted_by_team='BLACK')
        FriendlyGame.objects.filter(pk=game.pk).update(
            status='PENDING_VALIDATION')
        self.assertTrue(current_court_presence(self.complex).filter(pk=entry.pk).exists())
        FriendlyGame.objects.filter(pk=game.pk).update(
            status='COMPLETED', completed_at=timezone.now())
        self.assertTrue(current_court_presence(self.complex).filter(pk=entry.pk).exists())
        # Advancing the read clock cannot be defeated by a delayed validation.
        from billboard.presence_query import current_presence
        future = result.submitted_at + timedelta(hours=2, seconds=1)
        self.assertFalse(current_presence(now=future).filter(pk=entry.pk).exists())

    def test_friendly_evidence_never_overrides_departure_or_cancellation(self):
        from billboard.presence_query import current_court_presence
        game, entry = self._physical_game_with_expired_checkin()
        BillboardEntry.objects.filter(pk=entry.pk).update(is_active=False)
        self.assertFalse(current_court_presence(self.complex).filter(pk=entry.pk).exists())
        BillboardEntry.objects.filter(pk=entry.pk).update(is_active=True)
        FriendlyGame.objects.filter(pk=game.pk).update(status='CANCELLED')
        self.assertFalse(current_court_presence(self.complex).filter(pk=entry.pk).exists())
        FriendlyGame.objects.filter(pk=game.pk).update(
            status='ACTIVE', started_at=timezone.now()-timedelta(minutes=151))
        self.assertFalse(current_court_presence(self.complex).filter(pk=entry.pk).exists())

    def test_friendly_evidence_requires_same_physical_venue_and_recent_entry(self):
        from billboard.presence_query import current_court_presence
        game, entry = self._physical_game_with_expired_checkin()
        other = CourtComplex.objects.create(name='Other physical courts',
            latitude='38.100000', longitude='23.900000')
        FriendlyGame.objects.filter(pk=game.pk).update(court_complex=other)
        self.assertFalse(current_court_presence(self.complex).filter(pk=entry.pk).exists())
        FriendlyGame.objects.filter(pk=game.pk).update(court_complex=self.complex)
        self.complex.latitude = None
        self.complex.longitude = None
        self.complex.save(update_fields=['latitude', 'longitude'])
        self.assertFalse(current_court_presence(self.complex).filter(pk=entry.pk).exists())
