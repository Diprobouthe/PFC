from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0042_smart_prediction")]
    operations = [
        migrations.CreateModel(
            name="PlaceDiscovery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("saved", models.BooleanField(default=True)),
                ("proposed_at", models.DateTimeField(blank=True, null=True)),
                ("category_key", models.CharField(blank=True, max_length=20)),
                ("questionnaire_version", models.CharField(blank=True, max_length=32)),
                ("answers", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("sponsor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="discoveries", to="community.sponsor")),
                ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="place_discoveries", to="teams.player")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("sponsor", "player"), name="community_one_place_discovery"),
            ]},
        ),
    ]
