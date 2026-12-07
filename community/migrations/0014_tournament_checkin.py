from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("community", "0013_tournament_entry_fees"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TournamentCheckIn",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("opened_at", models.DateTimeField(auto_now_add=True)),
                ("last_requested_at", models.DateTimeField(blank=True, null=True)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("tournament", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="attendance_checkin", to="tournaments.tournament")),
            ],
        ),
        migrations.CreateModel(
            name="TournamentCheckInRecord",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("registration_id_snapshot", models.PositiveBigIntegerField()),
                ("status", models.CharField(choices=[("pending", "Awaiting confirmation"), ("self", "Self check-in"), ("gps", "GPS check-in"), ("manual", "Organizer verified"), ("absent", "Reported absent")], default="pending", max_length=10)),
                ("self_confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("gps_confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("operator_at", models.DateTimeField(blank=True, null=True)),
                ("checkin", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="records", to="community.tournamentcheckin")),
                ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
                ("operator_player", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="teams.player")),
                ("operator_user", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("checkin", "registration_id_snapshot", "player"), name="community_checkin_registration_unique")]},
        ),
    ]
