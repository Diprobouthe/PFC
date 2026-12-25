from datetime import timedelta
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from teams.models import Team
from tournaments.models import Tournament, TournamentTeam


class MeleePinCollisionTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.tournament = Tournament.objects.create(
            name="PIN collision regression", format="round_robin",
            start_date=now, end_date=now + timedelta(hours=1),
        )
        self.existing = Team.objects.create(name="Existing", pin="123456")

    def test_collision_retries_without_breaking_outer_transaction(self):
        with transaction.atomic():
            with patch("teams.models.generate_pin", side_effect=["123456", "654321"]) as generate:
                team = self.tournament._create_team_from_players([], "Temporary")
            self.assertEqual(generate.call_count, 2)
            self.assertEqual(team.pin, "654321")
            self.assertTrue(team.is_tournament_temp)
            self.assertTrue(TournamentTeam.objects.filter(tournament=self.tournament, team=team).exists())
            self.existing.refresh_from_db()
            self.assertEqual(self.existing.pin, "123456")

    def test_exhausted_retries_preserve_existing_team(self):
        with patch("teams.models.generate_pin", return_value="123456") as generate:
            with self.assertRaises(IntegrityError):
                self.tournament._create_team_from_players([], "Temporary")
        self.assertEqual(generate.call_count, 10)
        self.assertFalse(Team.objects.filter(name="Temporary").exists())
        self.assertFalse(TournamentTeam.objects.filter(tournament=self.tournament).exists())
        self.assertTrue(Team.objects.filter(pk=self.existing.pk, pin="123456").exists())
