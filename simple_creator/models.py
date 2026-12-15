from django.db import models
from django.utils import timezone
from django.utils.translation import get_language
from datetime import datetime, timedelta
from tournaments.models import Tournament
from courts.models import CourtComplex
from pfc_core.media_uploads import scenario_image_path


class TournamentScenario(models.Model):
    """Defines tournament scenarios (Fair, Madness, etc.)"""
    name = models.CharField(max_length=50, unique=True)
    display_name = models.CharField(max_length=100)
    description = models.TextField()
    image = models.ImageField(
        upload_to=scenario_image_path,
        null=True,
        blank=True,
        help_text='Optional image displayed on this Scenario card in the Simple Tournament Creator.',
    )
    is_free = models.BooleanField(default=False)
    requires_voucher = models.BooleanField(default=True)
    # Supported formats — controls which format cards appear in the user-facing creator.
    # Each scenario declares which team-size formats it supports.
    # Singles (Tête-à-tête) uses individual registration + temporary one-player teams,
    # NOT normal permanent one-player teams.
    supports_singles = models.BooleanField(
        default=False,
        help_text="Scenario supports Singles / Tête-à-tête (1-player individual entries, temporary teams)"
    )
    supports_doubles = models.BooleanField(
        default=True,
        help_text="Scenario supports Doubles (2-player entries)"
    )
    supports_triples = models.BooleanField(
        default=True,
        help_text="Scenario supports Triples (3-player entries)"
    )

    max_singles_players = models.IntegerField(default=24)
    max_doubles_players = models.IntegerField(default=12)
    max_triples_players = models.IntegerField(default=18)
    
    # Court complex configuration
    default_court_complex = models.ForeignKey(
        CourtComplex,
        on_delete=models.PROTECT,
        help_text="Court complex to use for tournaments with this scenario (required)"
    )
    
    # Virtual courts configuration
    max_courts = models.PositiveIntegerField(default=4, help_text="Maximum number of courts this scenario can use")
    recommended_courts = models.PositiveIntegerField(default=3, help_text="Default/recommended number of courts for this scenario")
    stages = models.JSONField(blank=True, null=True, help_text="Multi-stage tournament configuration (JSON format)")
    
    # Scenario mode — determines what kind of tournament is created
    scenario_mode = models.CharField(
        max_length=20,
        choices=[
            ('melee', 'Mêlée (individual registration, dynamic teams)'),
            ('super_melee', 'Super Mêlée (Mêlée + player shuffle after each round)'),
            ('team', 'Normal Team Tournament (existing team registration)'),
            ('vs_mode', 'VS Mode (Team vs Team, multi-format encounter)'),
        ],
        default='melee',
        help_text="Type of tournament this scenario creates"
    )

    # Legacy fixed-composition data retained for historical VS scenarios only.
    # New VS scenarios use the Independent Games generator and do not read it.
    vs_config = models.JSONField(
        null=True,
        blank=True,
        default=None,
        help_text=(
            'Legacy fixed VS composition retained for historical records. '
            'New VS scenarios use Independent Games and the Number of Games setting instead.'
        )
    )
    vs_default_num_matches = models.PositiveIntegerField(
        default=11,
        help_text=(
            'Default Number of Games for an Independent Games / VS Scenario. '
            'The creator may choose a different value of at least one game.'
        ),
    )

    # Optional existing certification configuration.  The created Tournament
    # receives this entity and uses the current certification processor.
    certifying_entity = models.ForeignKey(
        'cert_ratings.CertifyingEntity',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='scenarios',
        help_text='Optional Certifying Entity for tournaments created from this Scenario.',
    )

    # Pre-game court countdown (maps to Tournament.pregame_countdown_minutes)
    pregame_countdown_minutes = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Duration in minutes of the pre-game 'Find Your Court' countdown. Leave blank to use the system default (3 minutes)."
    )

    # Server-owned lineup selection window copied to each Tournament created
    # from this Scenario. Zero preserves the current immediate-default behavior.
    lineup_selection_seconds = models.PositiveIntegerField(
        default=0,
        help_text=(
            "Lineup / position selection window in seconds for each newly "
            "generated Round. Zero freezes valid default lineups immediately."
        ),
    )

    # Tournament configuration
    tournament_type = models.CharField(max_length=20, choices=[
        ('swiss', 'Swiss'),
        ('round_robin', 'Round Robin'),
        ('knockout', 'Knockout'),
        ('wtf', 'WTF (πετΑ Index)'),
        ('smart_swiss', 'Smart Swiss'),
        ('independent_games', 'Independent Games (VS only)'),
    ])
    num_rounds = models.IntegerField(default=3)
    matches_per_team = models.IntegerField(default=3)
    draft_type = models.CharField(max_length=20, choices=[
        ('balance', 'Balance Draft'),
        ('snake', 'Snake Draft'),
        ('random', 'Random Draft'),
    ])
    
    # Match timer configuration
    default_time_limit_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Default time limit in minutes for all matches in this scenario (optional)"
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    
    def save(self, *args, **kwargs):
        # VS has no generic algorithm and always permits all three normal
        # pétanque formats. The individual Match remains format-neutral until
        # equal lineups are selected at activation.
        if self.scenario_mode == 'vs_mode':
            self.tournament_type = 'independent_games'
            self.supports_singles = True
            self.supports_doubles = True
            self.supports_triples = True
        super().save(*args, **kwargs)

    def get_display_translation(self, language_code=None):
        """Return the current-language presentation copy, with safe legacy fallback."""
        language_code = (language_code or get_language() or 'en').split('-')[0]
        translation = self.display_translations.filter(language_code=language_code).first()
        return translation

    def get_localized_display_name(self, language_code=None):
        translation = self.get_display_translation(language_code)
        return (translation.display_name if translation and translation.display_name else self.display_name)

    def get_localized_description(self, language_code=None):
        translation = self.get_display_translation(language_code)
        return (translation.description if translation and translation.description else self.description)

    def __str__(self):
        return f"{self.display_name} ({'Free' if self.is_free else 'Voucher Required'})"
    
    def get_court_range(self):
        """Get the valid range of courts for this scenario"""
        return range(1, self.max_courts + 1)


class TournamentScenarioTranslation(models.Model):
    """Optional user-facing presentation copy for one Scenario and language."""

    LANGUAGE_CHOICES = [
        ('en', 'English'),
        ('el', 'Greek / Ελληνικά'),
    ]

    scenario = models.ForeignKey(
        TournamentScenario,
        on_delete=models.CASCADE,
        related_name='display_translations',
    )
    language_code = models.CharField(max_length=10, choices=LANGUAGE_CHOICES)
    display_name = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['scenario', 'language_code'],
                name='unique_scenario_display_translation_language',
            )
        ]
        ordering = ['language_code']

    def __str__(self):
        return f"{self.scenario.display_name} — {self.get_language_code_display()}"


class ScenarioTournamentSequence(models.Model):
    """Monotonic daily title sequence for one Scenario's created Tournaments.

    The allocation service locks the owning Scenario before advancing this
    counter, so simultaneous creator requests cannot receive the same title.
    The counter is intentionally scoped to the date printed in the title, not
    to an individual browser session or Tournament primary key.
    """

    scenario = models.ForeignKey(
        TournamentScenario,
        on_delete=models.CASCADE,
        related_name='tournament_title_sequences',
    )
    event_date = models.DateField()
    last_sequence = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['scenario', 'event_date'],
                name='unique_scenario_tournament_title_sequence_date',
            )
        ]
        ordering = ['scenario_id', 'event_date']
        verbose_name = 'Scenario tournament title sequence'
        verbose_name_plural = 'Scenario tournament title sequences'

    def __str__(self):
        return f'{self.scenario.display_name} — {self.event_date} #{self.last_sequence}'


class ScenarioStage(models.Model):
    """Model for individual stages within a scenario (template for tournament stages)"""
    STAGE_FORMATS = [
        ("swiss", "Swiss System"),
        ("smart_swiss", "Smart Swiss System"),
        ("wtf", "WTF (πετΑ Index)"),
        ("poule", "Poules/Groups"),
        ("knockout", "Knockout"),
        ("round_robin", "Round Robin"),
    ]
    
    scenario = models.ForeignKey(TournamentScenario, related_name="scenario_stages", on_delete=models.CASCADE)
    stage_number = models.PositiveIntegerField()
    name = models.CharField(max_length=100, blank=True)
    format = models.CharField(max_length=20, choices=STAGE_FORMATS)
    num_qualifiers = models.PositiveIntegerField(
        help_text="Number of teams advancing FROM this stage (0 for final stage)"
    )
    num_rounds_in_stage = models.PositiveIntegerField(
        default=1,
        help_text="Number of rounds within this stage (e.g., for Swiss)"
    )
    num_matches_per_team = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Number of matches per team for Incomplete Round Robin format (leave blank for full Round Robin)"
    )
    
    third_place_playoff = models.BooleanField(
        default=False,
        help_text="Optional bronze match in a final Knockout Stage; otherwise two shared third places.",
    )

    class Meta:
        unique_together = ("scenario", "stage_number")
        ordering = ["stage_number"]
    
    def clean(self):
        super().clean()
        if self.third_place_playoff and (
            self.format != "knockout"
            or (self.stage_number or 0) < 2
            or self.num_rounds_in_stage < 2
        ):
            from django.core.exceptions import ValidationError
            raise ValidationError({
                "third_place_playoff": (
                    "A bronze playoff needs a second-or-later Knockout Stage "
                    "with semifinals and a final."
                ),
            })

    def __str__(self):
        return f"Stage {self.stage_number}: {self.name} ({self.scenario.display_name})"


class VoucherCode(models.Model):
    """Voucher codes for paid tournament scenarios"""
    code = models.CharField(max_length=20, unique=True)
    scenario = models.ForeignKey(TournamentScenario, on_delete=models.CASCADE)
    is_used = models.BooleanField(default=False)
    used_at = models.DateTimeField(null=True, blank=True)
    used_for_tournament = models.ForeignKey(Tournament, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        status = "Used" if self.is_used else "Available"
        return f"{self.code} - {self.scenario.display_name} ({status})"
    
    def use_voucher(self, tournament):
        """Mark voucher as used for a specific tournament"""
        self.is_used = True
        self.used_at = timezone.now()
        self.used_for_tournament = tournament
        self.save()


class VenueVoucher(models.Model):
    """Single-use authorization for one tournament at a physical venue."""
    code = models.CharField(max_length=20, unique=True)
    court_complex = models.ForeignKey(CourtComplex, on_delete=models.PROTECT)
    is_used = models.BooleanField(default=False)
    used_at = models.DateTimeField(null=True, blank=True)
    used_for_tournament = models.ForeignKey(Tournament, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.court_complex} ({'Used' if self.is_used else 'Available'})"


class SimpleTournament(models.Model):
    """Simple tournament created through the user interface"""
    tournament = models.OneToOneField(Tournament, on_delete=models.CASCADE)
    scenario = models.ForeignKey(TournamentScenario, on_delete=models.CASCADE)
    format_type = models.CharField(max_length=20, choices=[
        ('singles', 'Singles / Tête-à-tête'),
        ('doubles', 'Doubles'),
        ('triples', 'Triples'),
        ('vs', 'VS / Independent Games'),
    ])
    
    # Court configuration - either real or virtual
    court_complex = models.ForeignKey(CourtComplex, null=True, blank=True, on_delete=models.CASCADE, 
                                     help_text="Real court complex (for advanced tournaments)")
    uses_virtual_courts = models.BooleanField(default=True, help_text="Whether this tournament uses virtual courts")
    num_courts = models.PositiveIntegerField(default=3, help_text="Number of virtual courts for this tournament")
    
    voucher_used = models.ForeignKey(VoucherCode, null=True, blank=True, on_delete=models.SET_NULL)
    
    # Auto-generated fields
    auto_start_date = models.DateTimeField()
    auto_end_date = models.DateTimeField()
    team_pins_generated = models.BooleanField(default=False)
    
    # Cleanup tracking
    is_completed = models.BooleanField(default=False)
    badges_assigned = models.BooleanField(default=False)
    players_restored = models.BooleanField(default=False)
    mele_teams_deleted = models.BooleanField(default=False)
    
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        court_info = self.court_complex.name if self.court_complex else "No courts"
        return f"{self.scenario.display_name} - {self.format_type.title()} ({court_info})"
    
    @classmethod
    def get_auto_dates(cls):
        """Generate automatic start and end dates (next day)"""
        tomorrow = timezone.now().date() + timedelta(days=1)
        start_date = timezone.make_aware(datetime.combine(tomorrow, datetime.min.time().replace(hour=9)))
        end_date = timezone.make_aware(datetime.combine(tomorrow, datetime.min.time().replace(hour=18)))
        return start_date, end_date
    
    def get_max_players(self):
        """Get maximum players based on format"""
        if self.format_type == 'singles':
            return getattr(self.scenario, 'max_singles_players', 24)
        elif self.format_type == 'doubles':
            return self.scenario.max_doubles_players
        else:
            return self.scenario.max_triples_players
    
    def check_completion(self):
        """Check if tournament is completed and trigger cleanup if needed"""
        if not self.is_completed and self.tournament.is_tournament_complete():
            self.is_completed = True
            self.save()
            self.auto_cleanup()
    
    def auto_cleanup(self):
        """Automatically cleanup tournament after completion"""
        if not self.is_completed:
            return
        
        try:
            # Assign badges (if system supports it)
            if not self.badges_assigned:
                # TODO: Implement badge assignment when system supports it
                self.badges_assigned = True
            
            # Restore players to original teams
            if not self.players_restored:
                self.tournament.restore_melee_players_to_original_teams()
                self.players_restored = True
            
            # P4 temporary Teams have no Player.team membership; retain every
            # Team referenced by Match or round-assignment history.
            if not self.mele_teams_deleted:
                from tournaments.melee_lifecycle import delete_unreferenced_temporary_teams
                delete_unreferenced_temporary_teams(self.tournament)
                self.mele_teams_deleted = True
            
            self.save()
            
        except Exception as e:
            # Log error but don't break the system
            print(f"Error during auto cleanup for tournament {self.tournament.id}: {e}")



class VirtualCourt(models.Model):
    """Virtual court for tournament-scoped court management"""
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name='virtual_courts',
                                  help_text="Tournament this virtual court belongs to")
    name = models.CharField(max_length=50, help_text="Virtual court name (e.g., VC-1, VC-2)")
    order = models.PositiveIntegerField(help_text="Display order of the court")
    is_active = models.BooleanField(default=True, help_text="Whether this virtual court is active")
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['tournament', 'order']
        unique_together = [('tournament', 'order')]
    
    def __str__(self):
        return f"{self.name} ({self.tournament.name})"
    
    @classmethod
    def create_for_tournament(cls, tournament, num_courts):
        """Create virtual courts for a tournament"""
        virtual_courts = []
        for i in range(1, num_courts + 1):
            virtual_court = cls.objects.create(
                tournament=tournament,
                name=f"VC-{i}",
                order=i
            )
            virtual_courts.append(virtual_court)
        return virtual_courts
    
    def get_court_number(self):
        """Get the court number from the name (for compatibility)"""
        if self.name.startswith('VC-'):
            return int(self.name.split('-')[1])
        return self.order
