from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [("community", "0041_sponsor_experience_profile"), ("teams", "0014_playerprofile_smart_learned")]
    operations = [migrations.CreateModel(
        name="SmartPrediction",
        fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("day", models.DateField()),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("version", models.PositiveSmallIntegerField()),
            ("utility", models.FloatField()),
            ("coverage", models.FloatField()),
            ("snapshot", models.JSONField(default=dict)),
            ("player", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="teams.player")),
            ("sponsor", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="community.sponsor")),
            ("review", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to="community.evidencebusinessreview")),
        ],
        options={"constraints": [models.UniqueConstraint(fields=("player", "sponsor", "day"), name="smart_prediction_daily_candidate")]},
    )]
