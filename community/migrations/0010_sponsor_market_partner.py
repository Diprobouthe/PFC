import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0009_sponsor_wallet")]
    operations = [
        migrations.CreateModel(
            name="SponsorAccess",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("link_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("pin_hash", models.CharField(blank=True, max_length=128)),
                ("version", models.PositiveBigIntegerField(default=1)),
                ("failed_attempts", models.PositiveSmallIntegerField(default=0)),
                ("locked_until", models.DateTimeField(blank=True, null=True)),
                ("sponsor", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                    related_name="partner_access", to="community.sponsor")),
            ],
        ),
        migrations.AddField(model_name="marketoffer", name="sponsor",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="offers", to="community.sponsor")),
        migrations.AddField(model_name="marketorder", name="sponsor",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="orders", to="community.sponsor")),
        migrations.AddField(model_name="marketorder", name="sponsor_name_snapshot",
            field=models.CharField(blank=True, max_length=200)),
        migrations.AddField(model_name="marketorder", name="closed_by_sponsor",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="deliveries", to="community.sponsor")),
        migrations.AddConstraint(model_name="marketorder",
            constraint=models.CheckConstraint(
                condition=models.Q(closed_by_sponsor__isnull=True) | models.Q(
                    closed_by__isnull=True, sponsor__isnull=False,
                    closed_by_sponsor=models.F("sponsor"), status="delivered"),
                name="community_partner_delivery_actor")),
    ]
