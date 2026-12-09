import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("community", "0014_tournament_checkin"),
        ("invites", "0006_collective_purchase_build"),
    ]
    operations = [
        migrations.AddField(model_name="marketoffer", name="collective_enabled",
                            field=models.BooleanField(default=False)),
        migrations.CreateModel(
            name="CollectivePurchase",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("title_snapshot", models.CharField(max_length=100)),
                ("description_snapshot", models.TextField(max_length=2000)),
                ("price_units", models.PositiveBigIntegerField()),
                ("offer_revision", models.DateTimeField()),
                ("deadline", models.DateTimeField(db_index=True)),
                ("status", models.CharField(max_length=12, default="open", choices=[("open", "Open"), ("purchased", "Purchased"), ("cancelled", "Cancelled")])),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("offer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="collective_purchases", to="community.marketoffer")),
                ("session", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="collective_purchase", to="invites.teambuildsession")),
                ("order", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="collective_purchase", to="community.marketorder")),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(price_units__gt=0), name="collective_price_positive"),
                models.CheckConstraint(condition=models.Q(status="purchased", order__isnull=False) |
                    models.Q(status__in=["open", "cancelled"], order__isnull=True), name="collective_order_status"),
            ]},
        ),
        migrations.CreateModel(
            name="CollectiveContribution",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("units", models.PositiveBigIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("purchase", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="contributions", to="community.collectivepurchase")),
                ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["purchase", "player"], name="collective_one_contribution"),
                models.CheckConstraint(condition=models.Q(units__gt=0), name="collective_contribution_positive"),
            ]},
        ),
    ]
