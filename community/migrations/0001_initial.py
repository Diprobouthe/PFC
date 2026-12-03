import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True
    dependencies = [("teams", "0012_playerprofile_share_practice_statistics")]
    operations = [
        migrations.CreateModel(
            name="Wallet",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("key", models.CharField(max_length=100, unique=True)),
                ("kind", models.CharField(choices=[("player", "Player"), ("escrow", "Escrow"), ("issuer", "Issuer")], max_length=10)),
                ("balance_units", models.BigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("player", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="community_wallet", to="teams.player")),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(("kind", "issuer"), ("balance_units__gte", 0), _connector="OR"), name="community_nonnegative_wallet"),
                models.CheckConstraint(condition=(models.Q(kind="player", player__isnull=False) | models.Q(kind__in=["escrow", "issuer"], player__isnull=True)), name="community_wallet_owner_kind"),
            ]},
        ),
        migrations.CreateModel(
            name="RewardPolicy",
            fields=[
                ("version", models.PositiveIntegerField(primary_key=True, serialize=False)),
                ("effective_at", models.DateTimeField(unique=True)),
                ("initial_units", models.PositiveBigIntegerField(default=100000)),
                ("presence_units", models.PositiveBigIntegerField(default=500)),
                ("friendly_participation_units", models.PositiveBigIntegerField(default=500)),
                ("friendly_initiation_units", models.PositiveBigIntegerField(default=1000)),
                ("result_submission_units", models.PositiveBigIntegerField(default=500)),
                ("result_validation_units", models.PositiveBigIntegerField(default=500)),
                ("training_units", models.PositiveBigIntegerField(default=500)),
                ("task_initiator_bps", models.PositiveSmallIntegerField(default=1000)),
            ],
            options={"ordering": ["-effective_at"], "constraints": [
                models.CheckConstraint(condition=models.Q(task_initiator_bps__lte=10000), name="community_bonus_bps_range"),
            ]},
        ),
        migrations.CreateModel(
            name="LedgerTransaction",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("event_key", models.CharField(max_length=200, unique=True)),
                ("fingerprint", models.CharField(max_length=64)),
                ("kind", models.CharField(choices=[("mint", "Mint"), ("transfer", "Transfer"), ("reserve", "Reserve"), ("settle", "Settle"), ("refund", "Refund"), ("burn", "Burn"), ("reversal", "Reversal")], max_length=10)),
                ("reason", models.CharField(max_length=80)),
                ("source_type", models.CharField(max_length=80)),
                ("source_id", models.CharField(max_length=100)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("policy", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="community.rewardpolicy")),
                ("reverses", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reversal", to="community.ledgertransaction")),
            ],
            options={"ordering": ["created_at", "id"], "indexes": [
                models.Index(fields=["source_type", "source_id"], name="community_source_idx"),
            ]},
        ),
        migrations.CreateModel(
            name="LedgerEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("delta_units", models.BigIntegerField()),
                ("transaction", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="entries", to="community.ledgertransaction")),
                ("wallet", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="entries", to="community.wallet")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("transaction", "wallet"), name="community_one_entry_per_wallet"),
                models.CheckConstraint(condition=~models.Q(delta_units=0), name="community_nonzero_entry"),
            ]},
        ),
    ]
