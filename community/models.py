"""Internal, non-redeemable Community Credits (1 CC = 1000 units)."""
import uuid
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, URLValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from pfc_core.media_uploads import business_photo_path
from pfc_core.place_ratings import PLACE_STAR_CHOICES


class BusinessCategory(models.Model):
    class Key(models.TextChoices):
        FOOD = "food", _("Food & Drink")
        ACCOMMODATION = "accommodation", _("Accommodation")
        TRANSPORT = "transport", _("Transport")
        SPORTS = "sports", _("Sports")
        SHOPPING = "shopping", _("Shopping")
        HEALTH = "health", _("Health & Wellness")
        ENTERTAINMENT = "entertainment", _("Entertainment & Culture")
        SERVICES = "services", _("Services")

    key = models.CharField(max_length=20, choices=Key.choices, primary_key=True)

    def __str__(self):
        return self.get_key_display()


class Sponsor(models.Model):
    """External community partner; deliberately not a sporting identity."""

    class Plan(models.TextChoices):
        BASIC = "basic", "Basic"
        ADVANCED = "advanced", "Advanced"

    name = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)
    plan = models.CharField(max_length=8, choices=Plan.choices, default=Plan.BASIC)
    corporate_discount_tier = models.CharField(max_length=6, choices=[("bronze", "Bronze"), ("silver", "Silver"), ("gold", "Gold")], default="bronze")
    corporate_discount_enabled = models.BooleanField(default=False)

    @property
    def has_advanced(self):
        return self.plan == self.Plan.ADVANCED

    categories = models.ManyToManyField(BusinessCategory, blank=True, related_name="businesses")
    messaging_representative = models.ForeignKey("teams.Player", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="represented_businesses", help_text=_("Authorized PFC Messaging representative for coupon requests."))
    public_address = models.CharField(max_length=250, blank=True)
    public_description = models.CharField(max_length=500, blank=True)
    public_url = models.URLField(max_length=500, blank=True,
                                 validators=[URLValidator(schemes=["http", "https"])])
    public_photo = models.ImageField(upload_to=business_photo_path, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                   validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                    validators=[MinValueValidator(-180), MaxValueValidator(180)])
    timezone_name = models.CharField(max_length=100, blank=True,
        help_text="IANA business timezone, e.g. Europe/Athens. Blank uses the staff device's local time.")
    presence_enabled = models.BooleanField(default=False, help_text="Enable pilot business Presence check-ins.")
    discoverable = models.BooleanField(
        default=False,
        help_text="Publish the business name, address and location in the PFC directory.",
    )
    experience_profile = models.JSONField(default=dict, blank=True)
    pick_expires_at = models.DateTimeField(null=True, blank=True, help_text="PFC Pick expiry; keep inactive until collaboration is accepted.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [models.CheckConstraint(condition=Q(pick_expires_at__isnull=True) | Q(is_active=False, presence_enabled=False, corporate_discount_enabled=False, messaging_representative__isnull=True), name="community_pick_no_partner_features")]
        indexes = [
            models.Index(fields=["latitude", "longitude"], name="community_sponsor_geo_idx"),
            models.Index(fields=["longitude"], name="community_sponsor_lon_idx"),
        ]

    def clean(self):
        super().clean()
        from .experience import validate_experience
        validate_experience(self.experience_profile)
        if self.pick_expires_at and (self.is_active or self.presence_enabled or self.corporate_discount_enabled or self.messaging_representative_id):
            raise ValidationError("PFC Picks must remain inactive as partners until accepted.")
        if self.timezone_name:
            try:
                ZoneInfo(self.timezone_name)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValidationError({"timezone_name": _("Enter a valid IANA timezone.")})
        if self.discoverable and (
            not (self.public_address or "").strip() or self.latitude is None or self.longitude is None
        ):
            raise ValidationError(_("Publishing a business requires a public address and coordinates."))

    def __str__(self):
        return self.name


class PlaceDiscovery(models.Model):
    """Private saved place and optional explicit community proposal."""

    sponsor = models.ForeignKey(Sponsor, on_delete=models.PROTECT, related_name="discoveries")
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT, related_name="place_discoveries")
    saved = models.BooleanField(default=True)
    proposed_at = models.DateTimeField(null=True, blank=True)
    category_key = models.CharField(max_length=20, blank=True)
    questionnaire_version = models.CharField(max_length=32, blank=True)
    answers = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["sponsor", "player"], name="community_one_place_discovery"),
        ]


class PartnerIntroduction(models.Model):
    """Owner-confirmed attribution, once per business."""
    sponsor = models.OneToOneField(Sponsor, on_delete=models.PROTECT, related_name="introduction")
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    confirmed_at = models.DateTimeField(auto_now_add=True)


class ExplorerDecision(models.Model):
    """One editorial decision per proposed place; never a public review."""
    sponsor = models.OneToOneField(Sponsor, on_delete=models.PROTECT, related_name="explorer_decision")
    discovery = models.ForeignKey(PlaceDiscovery, on_delete=models.PROTECT, related_name="editorial_decisions")
    approved = models.BooleanField()
    decided_at = models.DateTimeField(auto_now_add=True)


class BusinessLiveStatus(models.Model):
    """Latest qualitative report from authorized business staff, not visitor counts."""

    class Activity(models.TextChoices):
        CALM = "calm", _("Calm")
        LIVELY = "lively", _("Lively")
        VERY_LIVELY = "very_lively", _("Very lively")
        FULL = "full", _("Full")

    sponsor = models.OneToOneField(Sponsor, on_delete=models.CASCADE, related_name="live_status")
    activity = models.CharField(max_length=12, choices=Activity.choices, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def current_for(cls, sponsor):
        from django.utils import timezone
        return cls.objects.filter(sponsor=sponsor, activity__in=cls.Activity.values,
            updated_at__gt=timezone.now() - timedelta(minutes=30)).first()


class BusinessRating(models.Model):
    """One public review per player and participating business."""

    sponsor = models.ForeignKey(Sponsor, on_delete=models.CASCADE, related_name="ratings")
    player = models.ForeignKey("teams.Player", on_delete=models.CASCADE, related_name="business_ratings")
    stars = models.FloatField(choices=PLACE_STAR_CHOICES)
    comment = models.CharField(max_length=500, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["sponsor", "player"], name="community_business_one_rating"),
            models.CheckConstraint(
                condition=Q(stars__in=[value for value, _ in PLACE_STAR_CHOICES]),
                name="community_business_valid_stars",
            ),
        ]


class EvidenceBusinessReview(models.Model):
    """Structured review, isolated from legacy star ratings until rollout."""

    sponsor = models.ForeignKey(Sponsor, on_delete=models.CASCADE, related_name="evidence_reviews")
    player = models.ForeignKey("teams.Player", on_delete=models.CASCADE, related_name="evidence_business_reviews")
    category_key = models.CharField(max_length=20)
    questionnaire_version = models.CharField(max_length=32)
    answers = models.JSONField()
    personal_score = models.FloatField()
    visit_entry_id = models.PositiveBigIntegerField()
    visit_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["sponsor", "player"], name="community_evidence_one_review"),
            models.CheckConstraint(condition=Q(personal_score__gte=1, personal_score__lte=5),
                                   name="community_evidence_score_range"),
        ]


class SponsorAccess(models.Model):
    """One stable partner link; rotating the PIN invalidates old sessions."""
    sponsor = models.OneToOneField(Sponsor, on_delete=models.PROTECT, related_name="partner_access")
    link_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    pin_hash = models.CharField(max_length=128, blank=True)
    owner_pin_hash = models.CharField(max_length=128, blank=True)
    owner_version = models.PositiveBigIntegerField(default=1)
    owner_reviews_seen_at = models.DateTimeField(null=True, blank=True)
    owner_failed_attempts = models.PositiveSmallIntegerField(default=0)
    owner_locked_until = models.DateTimeField(null=True, blank=True)
    player_sponsorship_enabled = models.BooleanField(default=False)
    version = models.PositiveBigIntegerField(default=1)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)


class RepresentativeInvitation(models.Model):
    """Owner-issued consent request, not a message from a fabricated player."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sponsor = models.ForeignKey(Sponsor, on_delete=models.CASCADE, related_name="representative_invitations")
    player = models.ForeignKey("teams.Player", on_delete=models.CASCADE)
    access_version = models.PositiveBigIntegerField()
    owner_version = models.PositiveBigIntegerField()
    status = models.CharField(max_length=10, default="pending", choices=[
        ("pending", "Pending"), ("accepted", "Accepted"), ("declined", "Declined"),
        ("cancelled", "Cancelled"), ("expired", "Expired")])
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["sponsor"], condition=Q(status="pending"),
                                               name="representative_one_pending")]


class Wallet(models.Model):
    class Kind(models.TextChoices):
        PLAYER = "player", _("Player")
        ESCROW = "escrow", _("Escrow")
        ISSUER = "issuer", _("Issuer")
        TREASURY = "treasury", _("Community Treasury")
        SPONSOR = "sponsor", _("Sponsor")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    key = models.CharField(max_length=100, unique=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    player = models.OneToOneField(
        "teams.Player", null=True, blank=True, on_delete=models.PROTECT,
        related_name="community_wallet",
    )
    sponsor = models.OneToOneField(
        Sponsor, null=True, blank=True, on_delete=models.PROTECT,
        related_name="wallet",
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
                condition=(
                    Q(kind="player", player__isnull=False, sponsor__isnull=True)
                    | Q(kind="sponsor", sponsor__isnull=False, player__isnull=True)
                    | Q(kind__in=["escrow", "issuer", "treasury"],
                        player__isnull=True, sponsor__isnull=True)
                ),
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
    crowd_report_units = models.PositiveBigIntegerField(default=500)
    third_party_score_units = models.PositiveBigIntegerField(default=500)
    super_melee_units = models.PositiveBigIntegerField(default=3000)
    delegated_training_units = models.PositiveBigIntegerField(default=500)
    explorer_discovery_units = models.PositiveBigIntegerField(default=5000)
    partner_introduction_units = models.PositiveBigIntegerField(default=20000)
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
        MINT = "mint", _("Mint")
        TRANSFER = "transfer", _("Transfer")
        RESERVE = "reserve", _("Reserve")
        SETTLE = "settle", _("Settle")
        REFUND = "refund", _("Refund")
        BURN = "burn", _("Burn")
        REVERSAL = "reversal", _("Reversal")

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

class CommunityTask(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", _("Open")
        BUILDING = "building", _("Building team")
        ASSIGNED = "assigned", _("In progress")
        SUBMITTED = "submitted", _("Awaiting validation")
        COMPLETED = "completed", _("Completed")
        CANCELLED = "cancelled", _("Cancelled")

    class Category(models.TextChoices):
        MAINTENANCE = "maintenance", _("Court maintenance")
        CLEANING = "cleaning", _("Cleaning")
        EVENT = "event", _("Event organization")
        COMMUNITY = "community", _("Community support")
        OTHER = "other", _("Other")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    initiator = models.ForeignKey("teams.Player", on_delete=models.PROTECT,
                                  related_name="community_tasks_created")
    title = models.CharField(max_length=100)
    description = models.TextField(max_length=2000)
    category = models.CharField(max_length=20, choices=Category.choices)
    deadline = models.DateTimeField()
    team_size = models.PositiveSmallIntegerField()
    reward_units = models.PositiveBigIntegerField()
    policy = models.ForeignKey(RewardPolicy, on_delete=models.PROTECT)
    bonus_bps = models.PositiveSmallIntegerField()
    treasury_funded = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(team_size__gte=2, team_size__lte=20),
                                   name="community_task_team_size"),
            models.CheckConstraint(condition=Q(reward_units__gte=6), name="community_task_budget"),
        ]


class TaskTeam(models.Model):
    task = models.ForeignKey(CommunityTask, on_delete=models.PROTECT, related_name="builds")
    session = models.OneToOneField("invites.TeamBuildSession", on_delete=models.PROTECT,
                                   related_name="community_task_team")
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["task"], condition=Q(active=True),
                                               name="community_one_active_build")]


class TaskAction(models.Model):
    task = models.ForeignKey(CommunityTask, on_delete=models.PROTECT, related_name="actions")
    actor = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    action = models.CharField(max_length=24)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class CrowdReportEvent(models.Model):
    """Snapshot of a mutable Billboard report at the moment it was submitted."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    court_id_snapshot = models.PositiveBigIntegerField()
    report_id_snapshot = models.PositiveBigIntegerField()
    reported_count = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    rewarded = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["player", "-created_at"],
                                name="community_crowd_player_idx")]


class HelperEvent(models.Model):
    """Server-attested actor identity, separate from delegated participant."""
    kind = models.CharField(max_length=24)
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    source_id = models.CharField(max_length=100)
    evidence_id = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "player", "source_id", "evidence_id"],
                                    name="community_unique_helper_event"),
        ]
        indexes = [models.Index(fields=["kind", "source_id"], name="community_helper_source_idx")]


def offer_image_path(instance, filename):
    # Image form validates and re-encodes before storing.
    return f"community/offers/{instance.pk}/{uuid.uuid4().hex}.jpg"


class InventoryItem(models.Model):
    """Private available (uncommitted) stock; NULL sponsor means internal πετΑ."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sponsor = models.ForeignKey(Sponsor, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="inventory_items")
    name = models.CharField(max_length=100)
    variant = models.CharField(max_length=100, blank=True)
    quantity = models.PositiveIntegerField(default=0)
    image = models.BinaryField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "variant", "pk"]

    def __str__(self):
        return f"{self.name} — {self.variant}" if self.variant else self.name


class InventoryMovement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name="movements")
    delta = models.IntegerField()
    balance = models.PositiveIntegerField()
    reason = models.CharField(max_length=32)
    reference = models.CharField(max_length=100, blank=True)
    actor = models.ForeignKey("teams.Player", null=True, blank=True, on_delete=models.PROTECT)
    sponsor_access = models.ForeignKey(SponsorAccess, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]


class MarketOffer(models.Model):
    class Category(models.TextChoices):
        PRODUCT = "product", _("Item")
        SERVICE = "service", _("Service")
        PARTICIPATION = "participation", _("Tournament participation")
        TRAVEL = "travel", _("Travel / subsidy")
        OTHER = "other", _("Other")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=100)
    description = models.TextField(max_length=2000)
    category = models.CharField(max_length=20, choices=Category.choices)
    price_units = models.PositiveBigIntegerField(null=True, blank=True)
    cb_purchase_enabled = models.BooleanField(default=True)
    euro_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    bronze_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    silver_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    gold_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    sponsor_credit_units = models.PositiveBigIntegerField(default=0)
    reservation_required = models.BooleanField(default=False)
    collective_enabled = models.BooleanField(default=False)
    available_quantity = models.PositiveIntegerField()
    inventory_item = models.OneToOneField(InventoryItem, null=True, blank=True, on_delete=models.PROTECT,
                                          related_name="market_offer")
    image = models.ImageField(upload_to=offer_image_path, blank=True)
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    sponsor = models.ForeignKey(Sponsor, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="offers")
    created_by = models.ForeignKey("teams.Player", on_delete=models.PROTECT,
                                   related_name="market_offers_created")
    updated_by = models.ForeignKey("teams.Player", on_delete=models.PROTECT,
                                   related_name="market_offers_updated")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(price_units__isnull=True) | Q(price_units__gt=0),
                                   name="community_offer_price_positive"),
            models.CheckConstraint(condition=Q(cb_purchase_enabled=False) | Q(price_units__isnull=False),
                                   name="offer_cb_requires_price"),
            models.CheckConstraint(condition=Q(euro_price__isnull=True) | Q(euro_price__gt=0),
                                   name="offer_euro_positive"),
            models.CheckConstraint(condition=Q(bronze_price__isnull=True) |
                (Q(euro_price__isnull=False) & Q(bronze_price__gt=0) & Q(bronze_price__lt=models.F("euro_price"))),
                name="offer_bronze_valid"),
            models.CheckConstraint(condition=Q(silver_price__isnull=True) |
                (Q(euro_price__isnull=False) & Q(silver_price__gt=0) & Q(silver_price__lt=models.F("euro_price"))),
                name="offer_silver_valid"),
            models.CheckConstraint(condition=Q(gold_price__isnull=True) |
                (Q(euro_price__isnull=False) & Q(gold_price__gt=0) & Q(gold_price__lt=models.F("euro_price"))),
                name="offer_gold_valid"),
            models.CheckConstraint(condition=Q(gold_price__isnull=True) | Q(silver_price__isnull=True) |
                Q(gold_price__lte=models.F("silver_price")), name="offer_gold_silver_order"),
            models.CheckConstraint(condition=Q(silver_price__isnull=True) | Q(bronze_price__isnull=True) |
                Q(silver_price__lte=models.F("bronze_price")), name="offer_silver_bronze_order"),
            models.CheckConstraint(condition=Q(gold_price__isnull=True) | Q(bronze_price__isnull=True) |
                Q(gold_price__lte=models.F("bronze_price")), name="offer_gold_bronze_order"),
            models.CheckConstraint(
                condition=Q(sponsor_credit_units=0) | Q(sponsor__isnull=False),
                name="community_offer_credit_requires_sponsor"),
        ]


class MarketOrder(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Awaiting delivery")
        DELIVERED = "delivered", _("Delivered")
        REFUNDED = "refunded", _("Refunded")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    buyer = models.ForeignKey("teams.Player", on_delete=models.PROTECT,
                              related_name="community_orders")
    offer = models.ForeignKey(MarketOffer, on_delete=models.PROTECT, related_name="orders")
    sponsor = models.ForeignKey(Sponsor, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="orders")
    sponsor_name_snapshot = models.CharField(max_length=200, blank=True)
    sponsor_credit_units = models.PositiveBigIntegerField(default=0)
    closed_by_sponsor = models.ForeignKey(Sponsor, null=True, blank=True, on_delete=models.PROTECT,
                                          related_name="deliveries")
    prize_plan = models.OneToOneField("TournamentPrizePlan", null=True, blank=True,
        on_delete=models.PROTECT, related_name="collection_order")
    title_snapshot = models.CharField(max_length=100)
    description_snapshot = models.TextField(max_length=2000)
    price_units = models.PositiveBigIntegerField()
    offer_revision = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey("teams.Player", null=True, blank=True,
                                  on_delete=models.PROTECT, related_name="community_orders_closed")
    close_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(price_units__gt=0),
                                   name="community_order_price_positive"),
            models.CheckConstraint(
                condition=Q(sponsor_credit_units=0) | Q(sponsor__isnull=False),
                name="community_order_credit_requires_sponsor"),
            models.CheckConstraint(
                condition=Q(closed_by_sponsor__isnull=True) | Q(
                    closed_by__isnull=True, sponsor__isnull=False,
                    closed_by_sponsor=models.F("sponsor"), status="delivered"),
                name="community_partner_delivery_actor"),
        ]
        indexes = [models.Index(fields=["status", "created_at"], name="community_order_status_idx")]


class TreasuryBurn(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    units = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(units__gt=0),
                                               name="community_burn_positive")]


class CoachReportPurchase(models.Model):
    """Private, durable paid report. PDF bytes never enter list queries."""
    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        READY = "ready", _("Ready")
        FAILED = "failed", _("Failed")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT, related_name="coach_report_purchases")
    units = models.PositiveBigIntegerField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    filename = models.CharField(max_length=255, blank=True)
    pdf = models.BinaryField(null=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["player", "-created_at"], name="community_coach_history_idx")]
        constraints = [
            models.UniqueConstraint(fields=["player"], condition=Q(status="pending"),
                                    name="community_one_pending_coach"),
            models.CheckConstraint(condition=Q(units__gt=0), name="community_coach_positive_fee"),
        ]


class MarketPermission(models.Model):
    """Explicit administrative override of the legacy environment role.

    NONE is a durable revocation, not a missing record.
    """
    class Role(models.TextChoices):
        NONE = "none", _("No Market privileges")
        OPERATOR = "operator", _("Operator — QR deliveries only")
        MANAGER = "manager", _("Manager — full Market and Treasury authority")

    player = models.OneToOneField(
        "teams.Player", on_delete=models.PROTECT, related_name="market_permission",
    )
    role = models.CharField(max_length=8, choices=Role.choices, default=Role.NONE)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", editable=False,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Market permission"
        verbose_name_plural = "Market permissions"
        constraints = [
            models.CheckConstraint(
                condition=Q(role__in=["none", "operator", "manager"]),
                name="community_market_valid_role",
            ),
        ]

    def __str__(self):
        return f"{self.player} — {self.get_role_display()}"


class TournamentPrizePlan(models.Model):
    """Immutable funding terms; athletic results remain in tournaments."""
    class Status(models.TextChoices):
        RESERVED = "reserved", _("Funded")
        SETTLED = "settled", _("Awarded")
        CANCELLED = "cancelled", _("Cancelled")

    tournament = models.OneToOneField("tournaments.Tournament", on_delete=models.PROTECT,
                                       related_name="community_prize_plan")
    organizer = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    payer = models.ForeignKey(Wallet, on_delete=models.PROTECT)
    pool_units = models.PositiveBigIntegerField(default=0)
    offer = models.ForeignKey(MarketOffer, null=True, blank=True, on_delete=models.PROTECT)
    sponsor = models.ForeignKey(Sponsor, null=True, blank=True, on_delete=models.PROTECT)
    sponsor_units = models.PositiveBigIntegerField(default=0)
    sponsor_credit_units = models.PositiveBigIntegerField(default=0)
    title_snapshot = models.CharField(max_length=100, blank=True)
    description_snapshot = models.TextField(blank=True)
    sponsor_name_snapshot = models.CharField(max_length=200, blank=True)
    offer_revision = models.DateTimeField(null=True, blank=True)
    policy_version = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RESERVED)
    result = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    @property
    def total_units(self):
        return self.pool_units + self.sponsor_units

    @property
    def pool_credits(self):
        from decimal import Decimal
        return Decimal(self.pool_units) / 1000

    @property
    def sponsor_credits(self):
        from decimal import Decimal
        return Decimal(self.sponsor_units) / 1000

    @property
    def total_credits(self):
        from decimal import Decimal
        return Decimal(self.total_units) / 1000

    @property
    def community_funded(self):
        return self.payer.kind == Wallet.Kind.TREASURY

    @property
    def award_rows(self):
        from decimal import Decimal
        from teams.models import Player
        allocations = self.result.get("allocations", {})
        players = Player.objects.in_bulk([int(pid) for pid in allocations])
        return [{"name": players[int(pid)].name, "credits": Decimal(units) / 1000}
                for pid, units in sorted(allocations.items(), key=lambda row: (-row[1], int(row[0])))
                if int(pid) in players]


class TournamentEntryPlan(models.Model):
    """Entry fee or refundable participation guarantee, distinct from prizes."""
    class Mode(models.TextChoices):
        FEE = "fee", _("Entry fee")
        GUARANTEE = "guarantee", _("Participation Guarantee")
    class Status(models.TextChoices):
        OPEN = "open", _("Collecting")
        SETTLED = "settled", _("Completed")
        CANCELLED = "cancelled", _("Cancelled")

    tournament = models.OneToOneField("tournaments.Tournament", on_delete=models.PROTECT,
                                       related_name="community_entry_plan")
    organizer = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    beneficiary = models.ForeignKey(Wallet, on_delete=models.PROTECT)
    fee_units = models.PositiveBigIntegerField()
    mode = models.CharField(max_length=12, choices=Mode.choices, default=Mode.FEE)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    settled_units = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(fee_units__gt=0),
                                               name="community_entry_fee_positive")]

    @property
    def fee_credits(self):
        from decimal import Decimal
        return Decimal(self.fee_units) / 1000

    @property
    def is_guarantee(self):
        return self.mode == self.Mode.GUARANTEE

    @property
    def held_credits(self):
        from decimal import Decimal
        from django.db.models import Sum
        units = self.payments.filter(status__in=("held", "absent")).aggregate(n=Sum("units"))["n"] or 0
        return Decimal(units) / 1000

    @property
    def revenue_credits(self):
        if self.is_guarantee:
            return 0
        from decimal import Decimal
        from django.db.models import Sum
        units = self.payments.filter(status="held").aggregate(n=Sum("units"))["n"] or 0
        return Decimal(units if self.status == self.Status.OPEN else self.settled_units) / 1000

    @property
    def community_funded(self):
        return not self.is_guarantee and self.beneficiary.kind == Wallet.Kind.TREASURY


class TournamentEntryPayment(models.Model):
    """One explicit, authenticated payment per registration attempt."""
    class Status(models.TextChoices):
        HELD = "held", _("Reserved")
        SETTLED = "settled", _("Paid to organizer")
        REFUNDED = "refunded", _("Refunded")
        ABSENT = "absent", _("Confirmed absence — reserved")
        FORFEITED = "forfeited", _("Transferred to Community Treasury")

    plan = models.ForeignKey(TournamentEntryPlan, on_delete=models.PROTECT, related_name="payments")
    registration = models.OneToOneField("tournaments.MeleePlayer", on_delete=models.SET_NULL,
                                         null=True, blank=True, related_name="community_entry_payment")
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    units = models.PositiveBigIntegerField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.HELD)
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(units__gt=0), name="community_entry_payment_positive"),
            models.UniqueConstraint(fields=["plan", "player"], condition=Q(status="held"),
                                    name="community_one_held_entry_per_player"),
        ]


class TournamentCheckIn(models.Model):
    """Optional pre-draw attendance gate; no economic penalty is inferred."""
    tournament = models.OneToOneField("tournaments.Tournament", on_delete=models.CASCADE,
                                      related_name="attendance_checkin")
    opened_at = models.DateTimeField(auto_now_add=True)
    last_requested_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)


class TournamentCheckInRecord(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Awaiting confirmation")
        SELF = "self", _("Self check-in")
        GPS = "gps", _("GPS check-in")
        MANUAL = "manual", _("Organizer verified")
        ABSENT = "absent", _("Reported absent")

    checkin = models.ForeignKey(TournamentCheckIn, on_delete=models.CASCADE, related_name="records")
    registration_id_snapshot = models.PositiveBigIntegerField()
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    self_confirmed_at = models.DateTimeField(null=True, blank=True)
    gps_confirmed_at = models.DateTimeField(null=True, blank=True)
    operator_at = models.DateTimeField(null=True, blank=True)
    operator_player = models.ForeignKey("teams.Player", null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name="+")
    operator_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                      on_delete=models.SET_NULL, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["checkin", "registration_id_snapshot", "player"],
                                                name="community_checkin_registration_unique")]


class CollectivePurchase(models.Model):
    """One immutable Market objective; never a shared spendable wallet."""
    class Status(models.TextChoices):
        OPEN = "open", _("Open")
        PURCHASED = "purchased", _("Purchased")
        CANCELLED = "cancelled", _("Cancelled")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    offer = models.ForeignKey(MarketOffer, on_delete=models.PROTECT, related_name="collective_purchases")
    session = models.OneToOneField("invites.TeamBuildSession", on_delete=models.PROTECT,
                                   related_name="collective_purchase")
    title_snapshot = models.CharField(max_length=100)
    description_snapshot = models.TextField(max_length=2000)
    price_units = models.PositiveBigIntegerField()
    offer_revision = models.DateTimeField()
    deadline = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    order = models.OneToOneField(MarketOrder, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="collective_purchase")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(price_units__gt=0), name="collective_price_positive"),
            models.CheckConstraint(
                condition=Q(status="purchased", order__isnull=False) |
                          Q(status__in=["open", "cancelled"], order__isnull=True),
                name="collective_order_status"),
        ]


class CollectiveContribution(models.Model):
    purchase = models.ForeignKey(CollectivePurchase, on_delete=models.PROTECT, related_name="contributions")
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    units = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["purchase", "player"], name="collective_one_contribution"),
            models.CheckConstraint(condition=Q(units__gt=0), name="collective_contribution_positive"),
        ]


class SponsorGrant(models.Model):
    """Auditable one-way sponsorship, not a generic transfer or new issuance."""
    class Purpose(models.TextChoices):
        GENERAL = "general", _("General purpose")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sponsor = models.ForeignKey(Sponsor, on_delete=models.PROTECT, related_name="player_grants")
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT, related_name="sponsor_grants")
    units = models.PositiveBigIntegerField()
    purpose = models.CharField(max_length=20, choices=Purpose.choices, default=Purpose.GENERAL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(units__gt=0), name="sponsor_grant_positive"),
            models.CheckConstraint(condition=Q(purpose="general"), name="sponsor_grant_general_only"),
        ]


class DiscountPolicy(models.Model):
    """Append-only configuration revisions; no coupon is issued by editing a policy."""
    class Tier(models.TextChoices):
        BRONZE = "bronze", "Bronze"
        SILVER = "silver", "Silver"
        GOLD = "gold", "Gold"

    tier = models.CharField(max_length=6, choices=Tier.choices)
    cost_units = models.PositiveBigIntegerField()
    duration_days = models.PositiveIntegerField()
    max_uses = models.PositiveIntegerField(null=True, blank=True)
    max_uses_per_partner = models.PositiveIntegerField(null=True, blank=True)
    enabled = models.BooleanField(default=False)
    created_by = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.CheckConstraint(condition=Q(cost_units__gt=0, duration_days__gt=0),
                                   name="discount_policy_positive"),
            models.CheckConstraint(condition=Q(max_uses__isnull=True) | Q(max_uses__gt=0),
                                   name="discount_policy_total_positive"),
            models.CheckConstraint(condition=Q(max_uses_per_partner__isnull=True) | Q(max_uses_per_partner__gt=0),
                                   name="discount_policy_partner_positive"),
        ]


class DiscountPass(models.Model):
    """Personal or corporate privilege; issued terms are a historical snapshot."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT, related_name="discount_passes", null=True, blank=True)
    business = models.ForeignKey(Sponsor, on_delete=models.PROTECT, related_name="corporate_discount_passes", null=True, blank=True)
    business_period = models.DateField(null=True, blank=True)
    policy = models.ForeignKey(DiscountPolicy, on_delete=models.PROTECT)
    tier = models.CharField(max_length=6, choices=DiscountPolicy.Tier.choices)
    cost_units = models.PositiveBigIntegerField()
    duration_days = models.PositiveIntegerField()
    max_uses = models.PositiveIntegerField(null=True, blank=True)
    max_uses_per_partner = models.PositiveIntegerField(null=True, blank=True)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-issued_at", "-pk"]
        indexes = [models.Index(fields=["player", "expires_at"], name="discount_pass_player_exp")]
        constraints = [
            models.CheckConstraint(condition=Q(duration_days__gt=0) & (
                Q(player__isnull=False, business__isnull=True, business_period__isnull=True, cost_units__gt=0) |
                Q(player__isnull=True, business__isnull=False, business_period__isnull=False, cost_units=0)),
                name="discount_pass_holder_and_cost"),
            models.UniqueConstraint(fields=["business", "business_period"], name="discount_pass_business_month"),
            models.CheckConstraint(condition=Q(expires_at__gt=models.F("issued_at")),
                                   name="discount_pass_expiry"),
            models.CheckConstraint(condition=Q(max_uses__isnull=True) | Q(max_uses__gt=0),
                                   name="discount_pass_total_positive"),
            models.CheckConstraint(condition=Q(max_uses_per_partner__isnull=True) | Q(max_uses_per_partner__gt=0),
                                   name="discount_pass_partner_positive"),
        ]

    @property
    def holder_name(self):
        return self.business.name if self.business_id else self.player.name

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Issued discount pass terms cannot be edited")
        return super().save(*args, **kwargs)


class DiscountQR(models.Model):
    """Opaque one-use presentation of a privilege for a selected offer, not payment."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    privilege = models.ForeignKey(DiscountPass, on_delete=models.PROTECT, related_name="qr_tokens")
    selected_offer = models.ForeignKey(MarketOffer, null=True, blank=True, on_delete=models.PROTECT,
        related_name="selected_discount_qrs")
    selected_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    selected_sponsor = models.ForeignKey(Sponsor, null=True, blank=True, on_delete=models.PROTECT,
        related_name="selected_discount_qrs")
    business_actor = models.ForeignKey("teams.Player", on_delete=models.PROTECT, null=True, blank=True, related_name="corporate_discount_qrs")
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    invalidated_at = models.DateTimeField(null=True, blank=True)
    redeemed_at = models.DateTimeField(null=True, blank=True)
    sponsor = models.ForeignKey(Sponsor, null=True, blank=True, on_delete=models.PROTECT,
                                related_name="discount_uses")
    internal_actor = models.ForeignKey("teams.Player", null=True, blank=True,
        on_delete=models.PROTECT, related_name="internal_discount_uses")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["privilege"],
                condition=Q(invalidated_at__isnull=True, redeemed_at__isnull=True),
                name="discount_qr_one_current"),
            models.CheckConstraint(condition=Q(expires_at__gt=models.F("issued_at")),
                name="discount_qr_expiry"),
            models.CheckConstraint(condition=(
                Q(redeemed_at__isnull=True, sponsor__isnull=True, internal_actor__isnull=True) |
                Q(redeemed_at__isnull=False, sponsor__isnull=False, internal_actor__isnull=True, invalidated_at__isnull=True) |
                Q(redeemed_at__isnull=False, sponsor__isnull=True, internal_actor__isnull=False, invalidated_at__isnull=True)),
                name="discount_qr_use_pair"),
        ]
        indexes = [models.Index(fields=["privilege", "sponsor", "redeemed_at"],
                                name="discount_qr_usage_idx")]


class RemoteDiscountRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        ACCEPTED = "accepted", _("Accepted")
        DECLINED = "declined", _("Declined")
        CANCELLED = "cancelled", _("Cancelled")
        EXPIRED = "expired", _("Expired")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    privilege = models.ForeignKey(DiscountPass, on_delete=models.PROTECT, related_name="remote_requests")
    sponsor = models.ForeignKey(Sponsor, on_delete=models.PROTECT)
    offer = models.ForeignKey(MarketOffer, on_delete=models.PROTECT)
    invitation = models.OneToOneField("invites.Invitation", on_delete=models.PROTECT, related_name="remote_discount")
    redemption = models.OneToOneField(DiscountQR, null=True, blank=True, on_delete=models.PROTECT)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    terms = models.CharField(max_length=500)
    final_price = models.DecimalField(max_digits=10, decimal_places=2)
    expires_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["privilege"], condition=Q(status="pending"),
                                    name="remote_discount_one_pending"),
            models.CheckConstraint(condition=(Q(status="accepted", redemption__isnull=False) |
                (~Q(status="accepted") & Q(redemption__isnull=True))), name="remote_discount_redemption_pair"),
        ]

    @property
    def effective_status(self):
        from django.utils import timezone
        return self.Status.EXPIRED if self.status == self.Status.PENDING and self.expires_at <= timezone.now() else self.status


class DiscountRollout(models.Model):
    """Manager-controlled singleton, independent of the economic policy snapshots."""
    class Mode(models.TextChoices):
        DISABLED = "disabled", _("Disabled")
        TESTING = "testing", _("Testing")
        LIVE = "live", _("Live")

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    mode = models.CharField(max_length=8, choices=Mode.choices, default=Mode.DISABLED)
    player_ids = models.JSONField(default=list, blank=True)
    sponsor_ids = models.JSONField(default=list, blank=True)
    internal_testing = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)
    changed_by = models.ForeignKey("teams.Player", null=True, blank=True, on_delete=models.PROTECT)
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="discount_rollout_singleton"),
            models.CheckConstraint(condition=Q(mode__in=["disabled", "testing", "live"]),
                                   name="discount_rollout_valid_mode"),
        ]


class DiscountRolloutEvent(models.Model):
    revision = models.PositiveIntegerField(unique=True)
    mode = models.CharField(max_length=8, choices=DiscountRollout.Mode.choices)
    player_ids = models.JSONField(default=list, blank=True)
    sponsor_ids = models.JSONField(default=list, blank=True)
    internal_testing = models.BooleanField(default=False)
    actor = models.ForeignKey("teams.Player", on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-revision"]


class EvidenceReviewRollout(models.Model):
    """Database-backed global switch; absent row uses the legacy default."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Evidence review activation"
        verbose_name_plural = "Evidence review activation"
        constraints = [models.CheckConstraint(condition=Q(id=1), name="evidence_review_rollout_singleton")]

    def __str__(self):
        return "Evidence business reviews"


class SmartPrediction(models.Model):
    """Generated candidate, not evidence of an impression or a visit."""
    player = models.ForeignKey("teams.Player", on_delete=models.CASCADE)
    sponsor = models.ForeignKey(Sponsor, on_delete=models.CASCADE)
    day = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveSmallIntegerField()
    utility = models.FloatField()
    coverage = models.FloatField()
    snapshot = models.JSONField(default=dict)
    review = models.OneToOneField(EvidenceBusinessReview, null=True, blank=True,
                                  on_delete=models.SET_NULL)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["player", "sponsor", "day"],
                                               name="smart_prediction_daily_candidate")]
