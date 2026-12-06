from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0008_marketpermission")]
    operations = [
        migrations.CreateModel(
            name="Sponsor",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=200, unique=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["name", "pk"]},
        ),
        migrations.AlterField(
            model_name="wallet", name="kind",
            field=models.CharField(max_length=10, choices=[
                ("player", "Player"), ("escrow", "Escrow"), ("issuer", "Issuer"),
                ("treasury", "Community Treasury"), ("sponsor", "Sponsor"),
            ]),
        ),
        migrations.AddField(
            model_name="wallet", name="sponsor",
            field=models.OneToOneField(blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="wallet", to="community.sponsor"),
        ),
        migrations.RemoveConstraint(model_name="wallet", name="community_wallet_owner_kind"),
        migrations.AddConstraint(
            model_name="wallet",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(kind="player", player__isnull=False, sponsor__isnull=True)
                    | models.Q(kind="sponsor", sponsor__isnull=False, player__isnull=True)
                    | models.Q(kind__in=["escrow", "issuer", "treasury"],
                               player__isnull=True, sponsor__isnull=True)
                ),
                name="community_wallet_owner_kind",
            ),
        ),
    ]
