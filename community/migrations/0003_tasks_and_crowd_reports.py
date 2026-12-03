import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0002_initial_policy"), ("invites", "0005_task_build_type")]
    operations = [
        migrations.AddField(model_name="rewardpolicy", name="crowd_report_units",
                            field=models.PositiveBigIntegerField(default=500)),
        migrations.CreateModel(name="CommunityTask", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("title", models.CharField(max_length=100)),
            ("description", models.TextField(max_length=2000)),
            ("category", models.CharField(max_length=20, choices=[("maintenance", "Court maintenance"), ("cleaning", "Cleaning"), ("event", "Event organization"), ("community", "Community support"), ("other", "Other")])),
            ("deadline", models.DateTimeField()),
            ("team_size", models.PositiveSmallIntegerField()),
            ("reward_units", models.PositiveBigIntegerField()),
            ("bonus_bps", models.PositiveSmallIntegerField()),
            ("status", models.CharField(max_length=12, default="open", choices=[("open", "Open"), ("building", "Building team"), ("assigned", "In progress"), ("submitted", "Awaiting validation"), ("completed", "Completed"), ("cancelled", "Cancelled")])),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("initiator", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="community_tasks_created", to="teams.player")),
            ("policy", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="community.rewardpolicy")),
        ], options={"ordering": ["-created_at"], "constraints": [
            models.CheckConstraint(condition=models.Q(team_size__gte=2, team_size__lte=6), name="community_task_team_size"),
            models.CheckConstraint(condition=models.Q(reward_units__gte=6), name="community_task_budget"),
        ]}),
        migrations.CreateModel(name="TaskTeam", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("active", models.BooleanField(default=True)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("session", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="community_task_team", to="invites.teambuildsession")),
            ("task", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="builds", to="community.communitytask")),
        ], options={"constraints": [models.UniqueConstraint(fields=("task",), condition=models.Q(active=True), name="community_one_active_build")]}),
        migrations.CreateModel(name="TaskAction", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("action", models.CharField(max_length=24)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
            ("task", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="actions", to="community.communitytask")),
        ], options={"ordering": ["created_at", "id"]}),
        migrations.CreateModel(name="CrowdReportEvent", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("court_id_snapshot", models.PositiveBigIntegerField()),
            ("report_id_snapshot", models.PositiveBigIntegerField()),
            ("reported_count", models.PositiveIntegerField()),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("rewarded", models.BooleanField(default=False)),
            ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
        ], options={"indexes": [models.Index(fields=["player", "-created_at"], name="community_crowd_player_idx")]}),
    ]
