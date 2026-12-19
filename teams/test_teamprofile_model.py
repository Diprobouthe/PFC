"""Guard the canonical TeamProfile model and existing team-profile behavior."""
import ast
from pathlib import Path

from django.apps import apps
from django.test import SimpleTestCase, TestCase

from teams import models
from teams.models import Team, TeamProfile


class TeamProfileModelRegistrationTests(SimpleTestCase):
    def test_only_one_team_profile_declaration(self):
        module = ast.parse(Path(models.__file__).read_text(encoding="utf-8"))
        definitions = [
            node for node in ast.walk(module)
            if isinstance(node, ast.ClassDef) and node.name == "TeamProfile"
        ]
        self.assertEqual(len(definitions), 1)

    def test_registered_model_and_reverse_relation_share_identity(self):
        self.assertIs(apps.get_model("teams", "TeamProfile"), TeamProfile)
        self.assertIs(Team._meta.get_field("profile").related_model, TeamProfile)
        self.assertIs(Team.profile.related.related_model, TeamProfile)
        self.assertIs(TeamProfile._meta.get_field("team").remote_field.model, Team)
        self.assertEqual(TeamProfile._meta.db_table, "teams_teamprofile")


class TeamProfileBehaviorTests(TestCase):
    def test_team_creation_and_update_preserve_single_profile(self):
        team = Team.objects.create(name="Canonical profile test team")
        profile = TeamProfile.objects.get(team=team)
        self.assertIs(type(team.profile), TeamProfile)
        self.assertEqual(team.profile.pk, profile.pk)
        self.assertEqual(profile.profile_type, "minimal")
        profile.team_value = 175.5
        profile.badges = [{"name": "existing_award"}]
        profile.save(update_fields=["team_value", "badges"])
        team.name = "Renamed profile test team"
        team.save(update_fields=["name"])
        profile.refresh_from_db()
        self.assertEqual(profile.team_value, 175.5)
        self.assertEqual(profile.badges, [{"name": "existing_award"}])
        self.assertEqual(TeamProfile.objects.filter(team=team).count(), 1)

    def test_friendly_detection_does_not_create_or_modify_teams_or_profiles(self):
        before = (Team.objects.count(), TeamProfile.objects.count())
        self.assertIsNone(TeamProfile.detect_friendly_team())
        self.assertEqual((Team.objects.count(), TeamProfile.objects.count()), before)
        team = Team.objects.create(name="Friendly Games")
        before = (Team.objects.count(), TeamProfile.objects.count())
        initial = TeamProfile.objects.values().get(team=team)
        self.assertEqual(TeamProfile.detect_friendly_team(), team)
        self.assertEqual((Team.objects.count(), TeamProfile.objects.count()), before)
        self.assertEqual(TeamProfile.objects.values().get(team=team), initial)
