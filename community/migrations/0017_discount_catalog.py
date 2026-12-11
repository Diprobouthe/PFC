from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0016_sponsor_owner_wallet")]
    operations = [
        migrations.RemoveConstraint(model_name="marketoffer", name="community_offer_price_positive"),
        migrations.AlterField(model_name="marketoffer", name="price_units",
                              field=models.PositiveBigIntegerField(null=True, blank=True)),
        migrations.AddField(model_name="marketoffer", name="cb_purchase_enabled",
                            field=models.BooleanField(default=True)),
        migrations.AddField(model_name="marketoffer", name="euro_price",
                            field=models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)),
        migrations.AddField(model_name="marketoffer", name="bronze_price",
                            field=models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)),
        migrations.AddField(model_name="marketoffer", name="silver_price",
                            field=models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)),
        migrations.AddField(model_name="marketoffer", name="gold_price",
                            field=models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(price_units__isnull=True) | models.Q(price_units__gt=0), name="community_offer_price_positive")),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(cb_purchase_enabled=False) | models.Q(price_units__isnull=False), name="offer_cb_requires_price")),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(euro_price__isnull=True) | models.Q(euro_price__gt=0), name="offer_euro_positive")),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(bronze_price__isnull=True) | (models.Q(euro_price__isnull=False) &
                models.Q(bronze_price__gt=0) & models.Q(bronze_price__lt=models.F("euro_price"))), name="offer_bronze_valid")),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(silver_price__isnull=True) | (models.Q(euro_price__isnull=False) &
                models.Q(silver_price__gt=0) & models.Q(silver_price__lt=models.F("euro_price"))), name="offer_silver_valid")),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(gold_price__isnull=True) | (models.Q(euro_price__isnull=False) &
                models.Q(gold_price__gt=0) & models.Q(gold_price__lt=models.F("euro_price"))), name="offer_gold_valid")),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(gold_price__isnull=True) | models.Q(silver_price__isnull=True) |
                models.Q(gold_price__lte=models.F("silver_price")), name="offer_gold_silver_order")),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(silver_price__isnull=True) | models.Q(bronze_price__isnull=True) |
                models.Q(silver_price__lte=models.F("bronze_price")), name="offer_silver_bronze_order")),
        migrations.AddConstraint(model_name="marketoffer", constraint=models.CheckConstraint(
            condition=models.Q(gold_price__isnull=True) | models.Q(bronze_price__isnull=True) |
                models.Q(gold_price__lte=models.F("bronze_price")), name="offer_gold_bronze_order")),
        migrations.CreateModel(
            name="DiscountPolicy",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("tier", models.CharField(max_length=6, choices=[("bronze","Bronze"),("silver","Silver"),("gold","Gold")])),
                ("cost_units", models.PositiveBigIntegerField()),
                ("duration_days", models.PositiveIntegerField()),
                ("max_uses", models.PositiveIntegerField(null=True, blank=True)),
                ("max_uses_per_partner", models.PositiveIntegerField(null=True, blank=True)),
                ("enabled", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
            ],
            options={"ordering": ["-pk"], "constraints": [
                models.CheckConstraint(condition=models.Q(cost_units__gt=0, duration_days__gt=0), name="discount_policy_positive"),
                models.CheckConstraint(condition=models.Q(max_uses__isnull=True) | models.Q(max_uses__gt=0), name="discount_policy_total_positive"),
                models.CheckConstraint(condition=models.Q(max_uses_per_partner__isnull=True) | models.Q(max_uses_per_partner__gt=0), name="discount_policy_partner_positive"),
            ]},
        ),
    ]
