from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0036_business_live_status")]
    operations = [
        migrations.CreateModel(
            name="EvidenceBusinessReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("category_key", models.CharField(max_length=20)),
                ("questionnaire_version", models.CharField(max_length=32)),
                ("answers", models.JSONField()),
                ("personal_score", models.FloatField()),
                ("visit_entry_id", models.PositiveBigIntegerField()),
                ("visit_at", models.DateTimeField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("sponsor", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="evidence_reviews", to="community.sponsor")),
                ("player", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="evidence_business_reviews", to="teams.player")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("sponsor", "player"), name="community_evidence_one_review"),
                models.CheckConstraint(condition=models.Q(personal_score__gte=1, personal_score__lte=5), name="community_evidence_score_range"),
            ]},
        ),
    ]
