import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0018_discount_pass")]
    operations = [
        migrations.CreateModel(
            name="DiscountQR",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("issued_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField()),
                ("invalidated_at", models.DateTimeField(null=True, blank=True)),
                ("redeemed_at", models.DateTimeField(null=True, blank=True)),
                ("privilege", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="qr_tokens", to="community.discountpass")),
                ("sponsor", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT, related_name="discount_uses", to="community.sponsor")),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=["privilege"], condition=models.Q(invalidated_at__isnull=True, redeemed_at__isnull=True), name="discount_qr_one_current"),
                    models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("issued_at")), name="discount_qr_expiry"),
                    models.CheckConstraint(condition=(models.Q(redeemed_at__isnull=True, sponsor__isnull=True) | models.Q(redeemed_at__isnull=False, sponsor__isnull=False, invalidated_at__isnull=True)), name="discount_qr_use_pair"),
                ],
                "indexes": [models.Index(fields=["privilege", "sponsor", "redeemed_at"], name="discount_qr_usage_idx")],
            },
        ),
    ]
