from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0020_discount_rollout")]
    operations = [
        migrations.AddField(model_name="discountqr", name="internal_actor",
            field=models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="internal_discount_uses", to="teams.player")),
        migrations.RemoveConstraint(model_name="discountqr", name="discount_qr_use_pair"),
        migrations.AddConstraint(model_name="discountqr", constraint=models.CheckConstraint(
            condition=(models.Q(redeemed_at__isnull=True, sponsor__isnull=True, internal_actor__isnull=True) |
                models.Q(redeemed_at__isnull=False, sponsor__isnull=False, internal_actor__isnull=True, invalidated_at__isnull=True) |
                models.Q(redeemed_at__isnull=False, sponsor__isnull=True, internal_actor__isnull=False, invalidated_at__isnull=True)),
            name="discount_qr_use_pair")),
        migrations.AddField(model_name="discountrollout", name="internal_testing", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="discountrolloutevent", name="internal_testing", field=models.BooleanField(default=False)),
    ]
