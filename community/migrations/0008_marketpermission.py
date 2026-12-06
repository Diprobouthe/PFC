from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("community", "0007_coachreportpurchase"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="MarketPermission",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("role", models.CharField(max_length=8, default="none", choices=[
                    ("none", "No Market privileges"),
                    ("operator", "Operator — QR deliveries only"),
                    ("manager", "Manager — full Market and Treasury authority"),
                ])),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("player", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                    related_name="market_permission", to="teams.player")),
                ("updated_by", models.ForeignKey(blank=True, editable=False, null=True,
                    on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Market permission",
                "verbose_name_plural": "Market permissions",
                "constraints": [models.CheckConstraint(
                    condition=models.Q(role__in=["none", "operator", "manager"]),
                    name="community_market_valid_role")],
            },
        ),
    ]
