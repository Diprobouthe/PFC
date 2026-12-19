import random
import string
import logging
from django.db import IntegrityError, models, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from datetime import timedelta
from teams.models import Player
from courts.models import Court, CourtComplex

logger = logging.getLogger(__name__)


def generate_codename():
    """Generate a unique 6-character alphanumeric codename"""
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))


JOINABLE_STATUSES = ("DRAFT", "WAITING_FOR_PLAYERS")
JOIN_CODE_CONSTRAINT = "friendly_unique_joinable_match_number"
JOIN_CODE_RANDOM_ATTEMPTS = 16
JOIN_CODE_INSERT_ATTEMPTS = 8


class FriendlyJoinCodeUnavailable(ValueError):
    """All available join codes are reserved or contention prevented allocation."""


def _is_join_code_collision(error):
    """Retry only the specific allocation conflict, never unrelated DB failures."""
    cause = error.__cause__
    if getattr(getattr(cause, "diag", None), "constraint_name", None) == JOIN_CODE_CONSTRAINT:
        return True
    return str(error) == "UNIQUE constraint failed: friendly_games_friendlygame.match_number"


def generate_match_number():
    """Generate a candidate 4-digit join code (including leading zeroes)."""
    return ''.join(random.choices(string.digits, k=4))


class FriendlyGameActivationConflict(Exception):
    """Raised when Friendly participants are already in another unresolved game."""

    def __init__(self, player_names):
        self.player_names = tuple(player_names)
        super().__init__(', '.join(self.player_names))


class PlayerCodename(models.Model):
    """
    Separate table for player codenames - completely parallel to existing Player model.
    This ensures zero impact on existing tournament functionality.
    """
    player = models.OneToOneField(
        Player, 
        on_delete=models.CASCADE, 
        related_name='codename_profile'
    )
    codename = models.CharField(
        max_length=6, 
        unique=True, 
        default=generate_codename,
        help_text="Unique 6-character alphanumeric code for friendly game verification"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Player Codename"
        verbose_name_plural = "Player Codenames"
        
    def __str__(self):
        return f"{self.player.name} - {self.codename}"
    
    def save(self, *args, **kwargs):
        """Ensure codename is always unique"""
        if not self.codename:
            self.codename = generate_codename()
        
        # Ensure uniqueness
        while PlayerCodename.objects.filter(codename=self.codename).exclude(pk=self.pk).exists():
            self.codename = generate_codename()
            
        super().save(*args, **kwargs)




class FriendlyGame(models.Model):
    """
    Parallel friendly game system - completely separate from tournament matches.
    Enhanced with match numbers for joining and validation tracking.
    """
    GAME_STATUS_CHOICES = [
        ('DRAFT', _('Draft')),
        ('WAITING_FOR_PLAYERS', _('Waiting for Players')),
        ('READY', _('Ready to Play')),
        ('ACTIVE', _('In Progress')),
        ('PENDING_VALIDATION', _('Pending Validation')),
        ('COMPLETED', _('Completed')),
        ('CANCELLED', _('Cancelled')),
        ('EXPIRED', _('Expired')),
    ]
    
    VALIDATION_CHOICES = [
        ('NOT_VALIDATED', _('Not Validated')),
        ('PARTIALLY_VALIDATED', _('Partially Validated')), 
        ('FULLY_VALIDATED', _('Fully Validated')),
    ]
    
    name = models.CharField(max_length=100, help_text="Friendly game name/description")
    
    # Legacy PIN system (keeping for compatibility)
    game_pin = models.CharField(
        max_length=6, 
        unique=True, 
        null=True,
        blank=True,
        help_text="Legacy 6-digit PIN for this game"
    )
    
    # New match number system
    match_number = models.CharField(
        max_length=4,
        db_index=True,
        null=True,
        blank=True,
        help_text="4-digit match number for joining"
    )
    expires_at = models.DateTimeField(
        null=True, 
        blank=True,
        help_text="When this match number expires"
    )
    
    # Validation tracking
    validation_status = models.CharField(
        max_length=20, 
        choices=VALIDATION_CHOICES, 
        default='NOT_VALIDATED',
        help_text="Validation level based on codename usage"
    )
    
    status = models.CharField(
        max_length=20, 
        choices=GAME_STATUS_CHOICES, 
        default='WAITING_FOR_PLAYERS'
    )
    
    # Game details
    target_score = models.PositiveIntegerField(default=13, help_text="Points needed to win")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    
    # Scores
    black_team_score = models.PositiveIntegerField(default=0)
    white_team_score = models.PositiveIntegerField(default=0)

    # Creator / host — the player who created this game.
    # Only the creator can start the game.
    # Nullable for backwards compatibility with games created before this field.
    creator_player = models.ForeignKey(
        'teams.Player',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_friendly_games',
        help_text='Player who created this game (only they can start it)',
    )

    # The side selected at random when the Friendly Game begins. This is display
    # and notification context only; it does not alter score or result rules.
    starting_team = models.CharField(
        max_length=10,
        choices=[('BLACK', _('Black Team')), ('WHITE', _('White Team'))],
        blank=True,
        default='',
        help_text='Side selected at random to start the Friendly Game',
    )

    # ── Court assignment ─────────────────────────────────────────────────────
    court_complex = models.ForeignKey(
        CourtComplex,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='friendly_games',
        help_text='Court complex where this game is played',
    )
    court = models.ForeignKey(
        Court,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='friendly_games',
        help_text='Specific court where this game is played',
    )

    # ── Timed game (optional) ─────────────────────────────────────────────────
    is_timed = models.BooleanField(
        default=False,
        help_text='Whether this game has a time limit',
    )
    time_limit_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Time limit in minutes (only used when is_timed=True)',
    )
    timer_started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When the timer was started (game activated)',
    )
    timer_expired = models.BooleanField(
        default=False,
        help_text='Whether the time limit has been reached',
    )

    class Meta:
        verbose_name = "Friendly Game"
        verbose_name_plural = "Friendly Games"
        constraints = [
            models.UniqueConstraint(
                fields=["match_number"],
                condition=models.Q(status__in=JOINABLE_STATUSES),
                name=JOIN_CODE_CONSTRAINT,
            ),
        ]
        
    def __str__(self):
        if self.match_number:
            return f"{self.name} (Match #{self.match_number})"
        elif self.game_pin:
            return f"{self.name} (PIN: {self.game_pin})"
        else:
            return f"{self.name}"
    
    ACTIVE_OR_UNRESOLVED_STATUSES = ('ACTIVE', 'PENDING_VALIDATION')

    def _raise_if_active_friendly_conflicts_locked(self):
        """Raise when a participant is already in another unresolved Friendly.

        The caller must hold a transaction.  Participating Player rows are locked
        in a stable order so two overlapping activation attempts cannot both pass
        the availability check before either game is marked ACTIVE.
        """
        participant_ids = list(
            self.players.order_by('player_id').values_list('player_id', flat=True)
        )
        if not participant_ids:
            return

        # The player-row locks are the cross-game serialization point.  Every
        # first-party transition into ACTIVE uses this same guard.
        list(
            Player.objects.filter(id__in=participant_ids)
            .order_by('id')
            .select_for_update()
            .values_list('id', flat=True)
        )

        conflicts = (
            FriendlyGamePlayer.objects.filter(
                player_id__in=participant_ids,
                game__status__in=self.ACTIVE_OR_UNRESOLVED_STATUSES,
            )
            .exclude(game_id=self.pk)
            .select_related('player')
            .order_by('player__name', 'player_id')
        )
        player_names = []
        seen_player_ids = set()
        for conflict in conflicts:
            if conflict.player_id in seen_player_ids:
                continue
            seen_player_ids.add(conflict.player_id)
            player_names.append(conflict.player.name)

        if player_names:
            raise FriendlyGameActivationConflict(player_names)

    def activate(self, *, started_at=None, start_timer=False, choose_starting_team=False):
        """Atomically transition this Friendly to ACTIVE after overlap protection.

        Pre-game setup remains unrestricted.  This is the authoritative
        first-party transition for every path that makes a Friendly active.
        """
        if not self.pk:
            raise ValueError('A Friendly Game must be saved before activation.')

        with transaction.atomic():
            locked_game = type(self).objects.select_for_update().get(pk=self.pk)
            if locked_game.status != 'ACTIVE':
                locked_game._raise_if_active_friendly_conflicts_locked()
                locked_game.status = 'ACTIVE'
                update_fields = ['status']
                if choose_starting_team:
                    locked_game.starting_team = random.choice(['BLACK', 'WHITE'])
                    update_fields.append('starting_team')
                if started_at is not None:
                    locked_game.started_at = started_at
                    update_fields.append('started_at')
                    if start_timer and locked_game.is_timed and locked_game.time_limit_minutes:
                        locked_game.timer_started_at = started_at
                        update_fields.append('timer_started_at')
                locked_game.save(
                    update_fields=update_fields,
                    _activation_guard_held=True,
                )

        self.refresh_from_db()
        return self

    def save(self, *args, **kwargs):
        """Generate identifiers and protect direct transitions into ACTIVE."""
        activation_guard_held = kwargs.pop('_activation_guard_held', False)

        # Direct model/admin saves that move an existing Friendly into ACTIVE use
        # the same locked conflict check as the public activation paths.  The
        # dedicated activate() method holds these locks for the full transition.
        if self.pk and self.status == 'ACTIVE' and not activation_guard_held:
            with transaction.atomic():
                current_status = (
                    type(self).objects.select_for_update()
                    .filter(pk=self.pk)
                    .values_list('status', flat=True)
                    .first()
                )
                if current_status is not None and current_status != 'ACTIVE':
                    self._raise_if_active_friendly_conflicts_locked()
                return super().save(*args, **kwargs)

        # Allocate only when a game has no existing identifier. Preserve
        # historical codes and the legacy PIN path. The partial DB constraint
        # is the ultimate arbiter when two creators choose the same code.
        if not self.match_number and not self.game_pin:
            self.expires_at = timezone.now() + timedelta(hours=3)
            self.status = 'WAITING_FOR_PLAYERS'
            for _ in range(JOIN_CODE_INSERT_ATTEMPTS):
                self.match_number = self.generate_match_number()
                try:
                    with transaction.atomic(using=kwargs.get('using') or self._state.db):
                        return super().save(*args, **kwargs)
                except IntegrityError as exc:
                    if not _is_join_code_collision(exc):
                        raise
                    self.match_number = None
            raise FriendlyJoinCodeUnavailable("Could not reserve a game code. Please try again.")

        return super().save(*args, **kwargs)

    def generate_match_number(self):
        """Reserve a candidate among joinable games, not the historical archive."""
        reserved = FriendlyGame.objects.filter(status__in=JOINABLE_STATUSES).exclude(pk=self.pk)
        for _ in range(JOIN_CODE_RANDOM_ATTEMPTS):
            number = generate_match_number()
            reservation = reserved.filter(match_number=number)
            if not reservation.exists():
                return number
            # A timed-out, still-open reservation can be reclaimed without
            # touching a started/completed game or extending any code lifetime.
            if reservation.filter(expires_at__lt=timezone.now()).update(status='EXPIRED'):
                return number

        # Dense pools or repeated random collisions: inspect at most the 10,000
        # reserved four-digit values and choose a free one, or fail explicitly.
        reserved.filter(expires_at__lt=timezone.now()).update(status='EXPIRED')
        occupied = set(reserved.filter(match_number__regex=r'^[0-9]{4}$').values_list('match_number', flat=True))
        available = [f'{number:04d}' for number in range(10_000) if f'{number:04d}' not in occupied]
        if not available:
            raise FriendlyJoinCodeUnavailable("All 10,000 game codes are currently in use. Please try again later.")
        return random.choice(available)

    def generate_game_pin(self):
        """Generate unique 6-digit game PIN (legacy)"""
        while True:
            pin = ''.join(random.choices(string.digits, k=6))
            if not FriendlyGame.objects.filter(game_pin=pin).exists():
                return pin
    
    @property
    def has_open_join_code(self):
        return bool(self.match_number and self.status in JOINABLE_STATUSES and not self.is_expired())

    def is_expired(self):
        """Check if match number has expired"""
        if self.expires_at:
            return timezone.now() > self.expires_at
        return False

    def is_pre_start_expired(self):
        """
        Returns True if the game was created more than 10 minutes ago
        and has never been started (still WAITING_FOR_PLAYERS).
        Used to auto-expire stale unstarted games.
        """
        if self.status != 'WAITING_FOR_PLAYERS':
            return False
        age_seconds = (timezone.now() - self.created_at).total_seconds()
        return age_seconds > 600  # 10 minutes

    # ── Freshness scoring ────────────────────────────────────────────────────
    @property
    def age_minutes(self):
        """Minutes since creation."""
        return (timezone.now() - self.created_at).total_seconds() / 60

    @property
    def freshness_score(self):
        """
        0-100 score indicating how fresh this game is.
        Recently created games score highest; games older than 24h score 0.

        Thresholds:
            < 30 min  → 100
            < 1 h     → 90
            < 2 h     → 70
            < 6 h     → 50
            < 12 h    → 30
            < 24 h    → 10
            >= 24 h   → 0
        """
        age = self.age_minutes
        if age < 30:
            return 100
        elif age < 60:
            return 90
        elif age < 120:
            return 70
        elif age < 360:
            return 50
        elif age < 720:
            return 30
        elif age < 1440:
            return 10
        return 0

    @property
    def is_stale(self):
        """True when the game is older than 24 hours and should be expired."""
        return self.age_minutes >= 1440
    
    def update_validation_status(self):
        """Update validation status based on player codenames"""
        players = self.players.all()
        black_validated = players.filter(team='BLACK', codename_verified=True).exists()
        white_validated = players.filter(team='WHITE', codename_verified=True).exists()
        
        if black_validated and white_validated:
            self.validation_status = 'FULLY_VALIDATED'
        elif black_validated or white_validated:
            self.validation_status = 'PARTIALLY_VALIDATED'
        else:
            self.validation_status = 'NOT_VALIDATED'
        
        self.save()
    
    def can_start(self):
        """Check if game can be started - any players can participate"""
        # Must have at least 2 players (1 per team)
        if self.players.count() < 2:
            return False, "Game needs at least 2 players (1 per team)"
        
        # Must have players on both teams
        black_players = self.players.filter(team='BLACK').count()
        white_players = self.players.filter(team='WHITE').count()
        
        if black_players == 0:
            return False, "Black team needs at least 1 player"
        if white_players == 0:
            return False, "White team needs at least 1 player"
        
        # Game can start with any players - codename validation only required for result validation
        return True, "Game ready to start"
    
    def can_validate_result(self):
        """Check if result can be validated - requires at least one verified player per team"""
        # Check if at least one player on each team has a codename (current status, not stored field)
        from .models import PlayerCodename
        
        black_has_codename = False
        white_has_codename = False
        
        for game_player in self.players.all():
            try:
                # Check if player currently has a codename
                game_player.player.codename_profile.codename
                if game_player.team == 'BLACK':
                    black_has_codename = True
                elif game_player.team == 'WHITE':
                    white_has_codename = True
            except PlayerCodename.DoesNotExist:
                continue
        
        if not black_has_codename:
            return False, "Black team needs at least one player with verified codename to validate results"
        if not white_has_codename:
            return False, "White team needs at least one player with verified codename to validate results"
        
        return True, "Result can be validated"
    
    def is_fully_validated(self):
        """Check if both teams have at least one player with verified codename for result validation"""
        return self.validation_status == 'FULLY_VALIDATED'

    # ── Timer helpers (mirrors Match.time_remaining_seconds) ──────────────────
    @property
    def time_remaining_seconds(self):
        """Remaining seconds on the timer. None if untimed or not yet started."""
        if not self.is_timed or not self.time_limit_minutes or not self.timer_started_at:
            return None
        if self.status not in ('ACTIVE', 'PENDING_VALIDATION'):
            return None
        elapsed = timezone.now() - self.timer_started_at
        total = self.time_limit_minutes * 60
        remaining = total - elapsed.total_seconds()
        return int(max(0, remaining))

    @property
    def time_remaining_display(self):
        """MM:SS formatted time remaining."""
        remaining = self.time_remaining_seconds
        if remaining is None:
            return None
        return f"{int(remaining // 60):02d}:{int(remaining % 60):02d}"

    @property
    def timer_total_seconds(self):
        """Total timer duration in seconds. Returns None if not timed."""
        if not self.is_timed or not self.time_limit_minutes:
            return None
        return self.time_limit_minutes * 60

    @property
    def is_time_expired(self):
        """True when the timed game clock has run out."""
        remaining = self.time_remaining_seconds
        if remaining is None:
            return False
        return remaining == 0


class FriendlyGamePlayer(models.Model):
    """
    Player participation in friendly games with codename verification.
    Statistics only recorded when codename is verified.
    """
    TEAM_CHOICES = [
        ('BLACK', _('Black Team')),
        ('WHITE', _('White Team')),
    ]
    
    POSITION_CHOICES = [
        ('TIRER', _('Tirer')),
        ('POINTEUR', _('Pointeur')),
        ('MILIEU', _('Milieu')),
    ]
    
    game = models.ForeignKey(FriendlyGame, on_delete=models.CASCADE, related_name='players')
    player = models.ForeignKey(Player, on_delete=models.CASCADE)
    team = models.CharField(max_length=10, choices=TEAM_CHOICES)
    position = models.CharField(max_length=10, choices=POSITION_CHOICES)
    
    # Codename verification
    provided_codename = models.CharField(
        max_length=6, 
        blank=True, 
        help_text="Codename provided during game creation"
    )
    codename_verified = models.BooleanField(
        default=False,
        help_text="True if provided codename matches player's actual codename"
    )
    
    # Statistics (only recorded if codename_verified=True)
    points_scored = models.PositiveIntegerField(default=0)
    games_won = models.PositiveIntegerField(default=0)
    games_lost = models.PositiveIntegerField(default=0)
    
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = "Friendly Game Player"
        verbose_name_plural = "Friendly Game Players"
        unique_together = ['game', 'player']
        
    def __str__(self):
        verified_status = "✓" if self.codename_verified else "✗"
        return f"{self.player.name} ({self.team}) {verified_status}"
    
    def verify_codename(self):
        """Check if provided codename matches player's actual codename"""
        try:
            player_codename = self.player.codename_profile.codename
            self.codename_verified = (self.provided_codename == player_codename)
        except PlayerCodename.DoesNotExist:
            self.codename_verified = False
        self.save()
        return self.codename_verified


class FriendlyGameStatistics(models.Model):
    """
    Aggregated statistics for players across all friendly games.
    Only includes data from verified participations.
    """
    player = models.OneToOneField(
        Player, 
        on_delete=models.CASCADE, 
        related_name='friendly_stats'
    )
    
    # Overall statistics
    total_games = models.PositiveIntegerField(default=0)
    total_wins = models.PositiveIntegerField(default=0)
    total_losses = models.PositiveIntegerField(default=0)
    total_points = models.PositiveIntegerField(default=0)
    
    # Position-specific statistics
    pointer_games = models.PositiveIntegerField(default=0)
    milieu_games = models.PositiveIntegerField(default=0)
    tirer_games = models.PositiveIntegerField(default=0)
    flex_games = models.PositiveIntegerField(default=0)
    
    last_updated = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Friendly Game Statistics"
        verbose_name_plural = "Friendly Game Statistics"
        
    def __str__(self):
        return f"{self.player.name} - Friendly Stats"
    
    @property
    def win_rate(self):
        """Calculate win rate percentage"""
        if self.total_games == 0:
            return 0
        return round((self.total_wins / self.total_games) * 100, 1)
    
    def update_statistics(self):
        """Recalculate statistics from all verified game participations.

        codename_verified=True covers both:
        - Players who typed their own codename during game creation/join
        - Players added via QR scan (HMAC-verified identity, set at creation time)
        """
        verified_participations = FriendlyGamePlayer.objects.filter(
            player=self.player,
            codename_verified=True,  # True for both codename-typed AND QR-verified players
            game__status='COMPLETED'
        )
        
        self.total_games = verified_participations.count()
        self.total_wins = verified_participations.aggregate(
            total=models.Sum('games_won')
        )['total'] or 0
        self.total_losses = verified_participations.aggregate(
            total=models.Sum('games_lost')
        )['total'] or 0
        self.total_points = verified_participations.aggregate(
            total=models.Sum('points_scored')
        )['total'] or 0
        
        # Position-specific counts
        self.pointer_games = verified_participations.filter(position='POINTER').count()
        self.milieu_games = verified_participations.filter(position='MILIEU').count()
        self.tirer_games = verified_participations.filter(position='TIRER').count()
        self.flex_games = verified_participations.filter(position='FLEX').count()
        
        self.save()




class FriendlyGameResult(models.Model):
    """
    Model for storing friendly game results and validation - similar to tournament MatchResult.
    Enables two-step validation process: submit → validate → complete.
    """
    VALIDATION_ACTION_CHOICES = [
        ('agree', _('Agree with Result')),
        ('disagree', _('Disagree with Result')),
    ]
    
    game = models.OneToOneField(
        FriendlyGame, 
        related_name="result", 
        on_delete=models.CASCADE
    )
    
    # Team that submitted the result (BLACK or WHITE)
    submitted_by_team = models.CharField(
        max_length=10,
        choices=[('BLACK', _('Black Team')), ('WHITE', _('White Team'))],
        help_text="Which team submitted the result"
    )
    
    # Team that validated the result (BLACK or WHITE)
    validated_by_team = models.CharField(
        max_length=10,
        choices=[('BLACK', _('Black Team')), ('WHITE', _('White Team'))],
        null=True,
        blank=True,
        help_text="Which team validated the result"
    )
    
    # Validation action taken by the validating team
    validation_action = models.CharField(
        max_length=10,
        choices=VALIDATION_ACTION_CHOICES,
        null=True,
        blank=True,
        help_text="Action taken by validating team"
    )
    
    # Optional codenames for validation (for statistics)
    submitter_codename = models.CharField(
        max_length=6,
        blank=True,
        help_text="Codename of player who submitted result"
    )
    
    validator_codename = models.CharField(
        max_length=6,
        blank=True,
        help_text="Codename of player who validated result"
    )
    
    # Verification status for codenames
    submitter_verified = models.BooleanField(
        default=False,
        help_text="Whether submitter codename was verified"
    )
    
    validator_verified = models.BooleanField(
        default=False,
        help_text="Whether validator codename was verified"
    )
    
    # Additional validation fields
    notes = models.TextField(
        blank=True,
        help_text="Optional notes about the result"
    )
    
    # Timestamps
    submitted_at = models.DateTimeField(auto_now_add=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        verbose_name = "Friendly Game Result"
        verbose_name_plural = "Friendly Game Results"
    
    def __str__(self):
        return f"Result for {self.game.name} (#{self.game.match_number})"
    
    def get_other_team(self):
        """Get the team that should validate this result"""
        if self.submitted_by_team == 'BLACK':
            return 'WHITE'
        else:
            return 'BLACK'
    
    def is_pending_validation(self):
        """Check if result is waiting for validation"""
        return self.validated_by_team is None
    
    def validate_result(self, validating_team, action, validator_codename=None):
        """
        Validate the result with the given action and optional codename.
        Final validation status depends on both teams' codename participation.
        """
        from django.utils import timezone
        from courts.timezone_utils import get_court_local_now
        
        # Use court-local time if the game has a court complex assigned
        _result_complex = self.game.court_complex if self.game else None
        _result_now = get_court_local_now(_result_complex) if _result_complex else timezone.now()

        # A disagreement reopens play.  Use the same authoritative activation
        # guard before changing or deleting the pending result, so a conflict
        # leaves the unresolved result intact rather than partially mutating it.
        if action == 'disagree':
            self.game.activate()
            self.delete()
            return
        
        self.validated_by_team = validating_team
        self.validation_action = action
        self.validated_at = _result_now
        
        if validator_codename:
            self.validator_codename = validator_codename
            # Verify the codename belongs to a player from the validating team
            try:
                # Find players from the validating team
                validating_players = self.game.players.filter(team=validating_team)
                for game_player in validating_players:
                    try:
                        player_codename = game_player.player.codename_profile
                        if player_codename.codename == validator_codename:
                            self.validator_verified = True
                            # Also mark the game player as verified
                            game_player.codename_verified = True
                            game_player.provided_codename = validator_codename
                            game_player.save()
                            break
                    except PlayerCodename.DoesNotExist:
                        continue
            except Exception:
                pass
        
        self.save()
        
        # Update game status based on validation action
        if action == 'agree':
            self.game.status = 'COMPLETED'
            self.game.completed_at = _result_now
            self.game.save()
            try:
                from match_tracking.services import end_tracking_sessions
                end_tracking_sessions('game', self.game.id, 'match_completed')
            except Exception:
                pass  # Tracking cleanup must never block Friendly Game completion.
            
            # Update game validation status based on THREE-TIER system
            self._update_three_tier_validation_status()
            
            # CRITICAL FIX: Update player win/loss statistics
            self._update_player_win_loss_statistics()
            
            # ===== RATING SYSTEM INTEGRATION =====
            # Update player ratings after successful friendly game completion
            # This is completely separate from game completion and won't affect it if it fails
            try:
                from matches.rating_integration import update_friendly_game_ratings
                rating_result = update_friendly_game_ratings(self.game)
                if rating_result["success"]:
                    logger.info(f"Friendly game {self.game.id} rating updates: {rating_result.get('reason', 'completed successfully')}")
                else:
                    logger.warning(f"Friendly game {self.game.id} rating updates failed: {rating_result.get('reason', 'unknown error')}")
            except Exception as e:
                logger.error(f"Rating system error for friendly game {self.game.id}: {e}")
                # Continue with normal game completion - rating failures don't break games
            # ===== END RATING SYSTEM INTEGRATION =====
            # Only the existing successful validation path schedules rewards.
            from community.integration import schedule_reward
            schedule_reward('friendly', self.game_id)
            # Tracking cleanup can run before validation status is persisted.
            # Schedule once more at final validation; the ledger is idempotent.
            from community.broadcast_rewards import schedule_broadcast_reward
            schedule_broadcast_reward('game', self.game_id)
            
    
    def _update_three_tier_validation_status(self):
        """
        Update game validation status based on both teams' codename participation:
        - FULLY_VALIDATED: Both submitter AND validator provided valid codenames
        - PARTIALLY_VALIDATED: Only one team provided valid codename
        - NOT_VALIDATED: Neither team provided codenames
        """
        # Check if both submitter and validator provided valid codenames
        both_verified = self.submitter_verified and self.validator_verified
        
        # Check if at least one team provided a valid codename
        one_verified = self.submitter_verified or self.validator_verified
        
        if both_verified:
            self.game.validation_status = 'FULLY_VALIDATED'
        elif one_verified:
            self.game.validation_status = 'PARTIALLY_VALIDATED'
        else:
            self.game.validation_status = 'NOT_VALIDATED'
        
        self.game.save()
    
    def _update_player_win_loss_statistics(self):
        """
        Update player win/loss statistics based on the final game score.
        This is the CRITICAL FIX for the win/loss logic issue.
        """
        # Determine which team won based on scores
        black_score = self.game.black_team_score
        white_score = self.game.white_team_score
        
        if black_score > white_score:
            winning_team = 'BLACK'
            losing_team = 'WHITE'
        elif white_score > black_score:
            winning_team = 'WHITE'
            losing_team = 'BLACK'
        else:
            # Tie game - no wins or losses recorded
            return
        
        # Update winning team players
        winning_players = FriendlyGamePlayer.objects.filter(
            game=self.game,
            team=winning_team
        )
        for player in winning_players:
            player.games_won = 1
            player.games_lost = 0
            player.save()
        
        # Update losing team players
        losing_players = FriendlyGamePlayer.objects.filter(
            game=self.game,
            team=losing_team
        )
        for player in losing_players:
            player.games_won = 0
            player.games_lost = 1
            player.save()
        
        # Update aggregated statistics for all players in this game
        all_players = FriendlyGamePlayer.objects.filter(game=self.game)
        for game_player in all_players:
            try:
                stats, created = FriendlyGameStatistics.objects.get_or_create(
                    player=game_player.player
                )
                stats.update_statistics()
            except Exception:
                # Continue if there's an error with one player's stats
                continue

