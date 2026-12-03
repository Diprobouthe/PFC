import uuid
import community.models
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0004_helper_rewards")]
    operations = [
        migrations.AlterField(model_name="wallet", name="kind",
            field=models.CharField(max_length=10, choices=[("player", "Player"), ("escrow", "Escrow"), ("issuer", "Issuer"), ("treasury", "Community Treasury")])),
        migrations.RemoveConstraint(model_name="wallet", name="community_wallet_owner_kind"),
        migrations.AddConstraint(model_name="wallet", constraint=models.CheckConstraint(
            condition=models.Q(kind="player", player__isnull=False) | models.Q(kind__in=["escrow", "issuer", "treasury"], player__isnull=True),
            name="community_wallet_owner_kind")),
        migrations.AddField(model_name="communitytask", name="treasury_funded",
                            field=models.BooleanField(default=False)),
        migrations.CreateModel(name="MarketOffer", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("title", models.CharField(max_length=100)),
            ("description", models.TextField(max_length=2000)),
            ("category", models.CharField(max_length=20, choices=[("product", "Item"), ("service", "Service"), ("participation", "Tournament participation"), ("travel", "Travel / subsidy"), ("other", "Other")])),
            ("price_units", models.PositiveBigIntegerField()),
            ("available_quantity", models.PositiveIntegerField()),
            ("image", models.ImageField(blank=True, upload_to=community.models.offer_image_path)),
            ("is_active", models.BooleanField(default=True)),
            ("expires_at", models.DateTimeField(null=True, blank=True)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("updated_at", models.DateTimeField(auto_now=True)),
            ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="market_offers_created", to="teams.player")),
            ("updated_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="market_offers_updated", to="teams.player")),
        ], options={"ordering": ["-created_at"], "constraints": [models.CheckConstraint(condition=models.Q(price_units__gt=0), name="community_offer_price_positive")]}),
        migrations.CreateModel(name="MarketOrder", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("title_snapshot", models.CharField(max_length=100)),
            ("description_snapshot", models.TextField(max_length=2000)),
            ("price_units", models.PositiveBigIntegerField()),
            ("offer_revision", models.DateTimeField()),
            ("status", models.CharField(max_length=12, default="pending", choices=[("pending", "Awaiting delivery"), ("delivered", "Delivered"), ("refunded", "Refunded")])),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("closed_at", models.DateTimeField(null=True, blank=True)),
            ("close_reason", models.CharField(max_length=200, blank=True)),
            ("buyer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="community_orders", to="teams.player")),
            ("offer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="orders", to="community.marketoffer")),
            ("closed_by", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT, related_name="community_orders_closed", to="teams.player")),
        ], options={"ordering": ["-created_at"], "constraints": [models.CheckConstraint(condition=models.Q(price_units__gt=0), name="community_order_price_positive")],
                     "indexes": [models.Index(fields=["status", "created_at"], name="community_order_status_idx")]}),
        migrations.CreateModel(name="TreasuryBurn", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("units", models.PositiveBigIntegerField()),
            ("reason", models.CharField(max_length=200)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
        ], options={"constraints": [models.CheckConstraint(condition=models.Q(units__gt=0), name="community_burn_positive")]}),
    ]
