import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0017_discount_catalog")]
    operations = [
        migrations.CreateModel(
            name="DiscountPass",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("tier", models.CharField(max_length=6, choices=[("bronze","Bronze"),("silver","Silver"),("gold","Gold")])),
                ("cost_units", models.PositiveBigIntegerField()),
                ("duration_days", models.PositiveIntegerField()),
                ("max_uses", models.PositiveIntegerField(null=True, blank=True)),
                ("max_uses_per_partner", models.PositiveIntegerField(null=True, blank=True)),
                ("issued_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField()),
                ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="discount_passes", to="teams.player")),
                ("policy", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="community.discountpolicy")),
            ],
            options={
                "ordering": ["-issued_at", "-pk"],
                "indexes": [models.Index(fields=["player", "expires_at"], name="discount_pass_player_exp")],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(cost_units__gt=0, duration_days__gt=0), name="discount_pass_positive"),
                    models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("issued_at")), name="discount_pass_expiry"),
                    models.CheckConstraint(condition=models.Q(max_uses__isnull=True) | models.Q(max_uses__gt=0), name="discount_pass_total_positive"),
                    models.CheckConstraint(condition=models.Q(max_uses_per_partner__isnull=True) | models.Q(max_uses_per_partner__gt=0), name="discount_pass_partner_positive"),
                ],
            },
        ),
    ]
