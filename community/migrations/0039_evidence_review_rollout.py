from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0038_sponsoraccess_owner_reviews_seen_at")]
    operations = [
        migrations.CreateModel(
            name="EvidenceReviewRollout",
            fields=[
                ("id", models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ("enabled", models.BooleanField(default=False)),
                ("changed_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "Evidence review activation",
                "verbose_name_plural": "Evidence review activation",
                "constraints": [models.CheckConstraint(condition=models.Q(id=1), name="evidence_review_rollout_singleton")],
            },
        ),
    ]
