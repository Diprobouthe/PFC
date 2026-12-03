"""Internal, non-redeemable Community Credits (1 CC = 1000 units)."""
import uuid

from django.db import models
from django.db.models import Q


class Wallet(models.Model):
    class Kind(models.TextChoices):
        PLAYER = "player", "Player"
        ESCROW = "escrow", "Escrow"
        ISSUER = "issuer", "Issuer"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    key = models.CharField(max_length=100, unique=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    player = models.OneToOneField(
        "teams.Player", null=True, blank=True, on_delete=models.PROTECT,
        related_name="community_wallet",
    )
    balance_units = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(kind="issuer") | Q(balance_units__gte=0),
                name="community_nonnegative_wallet",
            ),
            models.CheckConstraint(
                condition=(Q(kind="player", player__isnull=False) |
                           Q(kind__in=["escrow", "issuer"], player__isnull=True)),
                name="community_wallet_owner_kind",
            ),
        ]


class RewardPolicy(models.Model):
    """Versioned schedule. Publish a new row instead of editing old terms."""
    version = models.PositiveIntegerField(primary_key=True)
    effective_at = models.DateTimeField(unique=True)
    initial_units = models.PositiveBigIntegerField(default=100000)
    presence_units = models.PositiveBigIntegerField(default=500)
    friendly_participation_units = models.PositiveBigIntegerField(default=500)
    friendly_initiation_units = models.PositiveBigIntegerField(default=1000)
    result_submission_units = models.PositiveBigIntegerField(default=500)
    result_validation_units = models.PositiveBigIntegerField(default=500)
    training_units = models.PositiveBigIntegerField(default=500)
    task_initiator_bps = models.PositiveSmallIntegerField(default=1000)

    class Meta:
        ordering = ["-effective_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(task_initiator_bps__lte=10000),
                name="community_bonus_bps_range",
            ),
        ]


class LedgerTransaction(models.Model):
    class Kind(models.TextChoices):
        MINT = "mint", "Mint"
        TRANSFER = "transfer", "Transfer"
        RESERVE = "reserve", "Reserve"
        SETTLE = "settle", "Settle"
        REFUND = "refund", "Refund"
        BURN = "burn", "Burn"
        REVERSAL = "reversal", "Reversal"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_key = models.CharField(max_length=200, unique=True)
    fingerprint = models.CharField(max_length=64)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    reason = models.CharField(max_length=80)
    source_type = models.CharField(max_length=80)
    source_id = models.CharField(max_length=100)
    policy = models.ForeignKey(RewardPolicy, null=True, blank=True,
                               on_delete=models.PROTECT)
    reverses = models.OneToOneField("self", null=True, blank=True,
                                   on_delete=models.PROTECT,
                                   related_name="reversal")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["source_type", "source_id"],
                                name="community_source_idx")]


class LedgerEntry(models.Model):
    transaction = models.ForeignKey(LedgerTransaction, on_delete=models.PROTECT,
                                    related_name="entries")
    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT,
                               related_name="entries")
    delta_units = models.BigIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["transaction", "wallet"],
                                    name="community_one_entry_per_wallet"),
            models.CheckConstraint(condition=~Q(delta_units=0),
                                   name="community_nonzero_entry"),
        ]
