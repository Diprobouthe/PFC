import uuid
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [("community", "0006_historical_opening")]
    operations = [
        migrations.CreateModel(
            name="CoachReportPurchase",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="coach_report_purchases", to="teams.player")),
                ("units", models.PositiveBigIntegerField()),
                ("status", models.CharField(max_length=8, choices=[("pending", "Pending"), ("ready", "Ready"), ("failed", "Failed")], default="pending")),
                ("filename", models.CharField(max_length=255, blank=True)),
                ("pdf", models.BinaryField(null=True, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("closed_at", models.DateTimeField(null=True, blank=True)),
            ],
            options={
                "ordering": ["-created_at"],
                "indexes": [models.Index(fields=["player", "-created_at"], name="community_coach_history_idx")],
                "constraints": [
                    models.UniqueConstraint(fields=["player"], condition=models.Q(status="pending"), name="community_one_pending_coach"),
                    models.CheckConstraint(condition=models.Q(units__gt=0), name="community_coach_positive_fee"),
                ],
            },
        ),
    ]
