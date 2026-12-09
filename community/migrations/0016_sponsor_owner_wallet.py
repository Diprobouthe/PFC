import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0015_collective_purchase")]
    operations = [
        migrations.AddField(model_name="sponsoraccess", name="owner_pin_hash",
                            field=models.CharField(max_length=128, blank=True)),
        migrations.AddField(model_name="sponsoraccess", name="owner_version",
                            field=models.PositiveBigIntegerField(default=1)),
        migrations.AddField(model_name="sponsoraccess", name="owner_failed_attempts",
                            field=models.PositiveSmallIntegerField(default=0)),
        migrations.AddField(model_name="sponsoraccess", name="owner_locked_until",
                            field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name="sponsoraccess", name="player_sponsorship_enabled",
                            field=models.BooleanField(default=False)),
        migrations.CreateModel(
            name="SponsorGrant",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("units", models.PositiveBigIntegerField()),
                ("purpose", models.CharField(max_length=20, choices=[("general", "General purpose")], default="general")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("sponsor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="player_grants", to="community.sponsor")),
                ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="sponsor_grants", to="teams.player")),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(units__gt=0), name="sponsor_grant_positive"),
                models.CheckConstraint(condition=models.Q(purpose="general"), name="sponsor_grant_general_only"),
            ]},
        ),
    ]
