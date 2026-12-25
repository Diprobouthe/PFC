from pfc_core.media_uploads import tournament_banner_path
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone
from teams.models import Team
from courts.models import Court
import math
import random # Import random for shuffling
import json
import logging

# Get logger for tournaments app
logger = logging.getLogger('tournaments')

class Tournament(models.Model):
    """Tournament model for storing tournament information"""
    TOURNAMENT_FORMATS = [
        ("round_robin", "Round Robin"),
        ("knockout", "Knockout"),
        ("swiss", "Swiss System"),
        ("smart_swiss", "Smart Swiss System"),
        ("wtf", "WTF (πετΑ Index)"),
        ("multi_stage", "Multi-Stage"),
        ("independent_games", "Independent Games (VS)"),
    ]
    
    PLAY_FORMATS = [
        ("triplets", "Triplets (3 players)"),
        ("doublets", "Doublets (2 players)"),
        ("tete_a_tete", "Tête-à-tête (1 player)"),
        ("mixed", "Mixed Formats"),
    ]

    AUTOMATION_STATUS_CHOICES = [
        ("idle", "Idle"),
        ("processing", "Processing"),
        ("error", "Error"),
        ("completed", "Completed"),
    ]
    
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    report_notes = models.TextField(
        blank=True, default="",
        help_text="Organizer observations printed on the tournament PDF report.",
    )
    format = models.CharField(max_length=20, choices=TOURNAMENT_FORMATS, default="knockout")
    play_format = models.CharField(max_length=20, choices=PLAY_FORMATS)
    has_triplets = models.BooleanField(default=False)
    has_doublets = models.BooleanField(default=False)
    has_tete_a_tete = models.BooleanField(default=False)
    start_date = models.DateTimeField()
    end_date = models.DateTimeField()
    is_active = models.BooleanField(default=True)
    is_archived = models.BooleanField(default=False)
    is_multi_stage = models.BooleanField(default=False)
    teams = models.ManyToManyField(Team, through="TournamentTeam")
    courts = models.ManyToManyField(Court, through="TournamentCourt")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    current_round_number = models.PositiveIntegerField(null=True, blank=True, default=0, help_text="Current round being played or 0 if not started")
    automation_status = models.CharField(max_length=20, choices=AUTOMATION_STATUS_CHOICES, default="idle", help_text="Status of the automated round generation")
    
    # New field for match type configuration
    allowed_match_types = models.JSONField(
        default=dict,
        blank=True,
        help_text="Configuration for allowed match types (doublet, triplet, tete_a_tete) and mixed matches"
    )
    
    # Mêlée Mode fields
    is_melee = models.BooleanField(
        default=False,
        help_text="Enable Mêlée mode for individual player registration"
    )
    melee_format = models.CharField(
        max_length=20,
        choices=[
            ("tete_a_tete", "Tête-à-tête (1 player — individual)"),
            ("doublets", "Doublettes (2 players)"),
            ("triplets", "Triplettes (3 players)"),
        ],
        blank=True,
        null=True,
        help_text="Team format for Mêlée mode (only used when is_melee=True)"
    )
    melee_teams_generated = models.BooleanField(
        default=False,
        help_text="Whether Mêlée teams have been automatically generated"
    )
    MELEE_TEAM_ALGORITHM_RANDOM = "random"
    MELEE_TEAM_ALGORITHM_BALANCED = "balanced"
    MELEE_TEAM_ALGORITHM_SNAKE_DRAFT = "snake_draft"
    MELEE_TEAM_ALGORITHM_CHOICES = [
        (MELEE_TEAM_ALGORITHM_RANDOM, "Random"),
        (MELEE_TEAM_ALGORITHM_BALANCED, "Balanced"),
        (MELEE_TEAM_ALGORITHM_SNAKE_DRAFT, "Snake Draft"),
    ]
    melee_team_algorithm = models.CharField(
        max_length=20,
        choices=MELEE_TEAM_ALGORITHM_CHOICES,
        default=MELEE_TEAM_ALGORITHM_RANDOM,
        help_text=(
            "Canonical Mêlée team-generation algorithm. Snake Draft is retained "
            "for Super Mêlée doubles round transitions."
        ),
    )
    MELEE_ROSTER_MODE_LEGACY = "legacy_transferred"
    MELEE_ROSTER_MODE_ASSIGNMENT = "assignment_based"
    MELEE_ROSTER_MODE_CHOICES = [
        (
            MELEE_ROSTER_MODE_LEGACY,
            "Legacy temporary Player.team transfer",
        ),
        (
            MELEE_ROSTER_MODE_ASSIGNMENT,
            "Round-assignment roster",
        ),
    ]
    melee_roster_mode = models.CharField(
        max_length=32,
        choices=MELEE_ROSTER_MODE_CHOICES,
        default=MELEE_ROSTER_MODE_LEGACY,
        help_text=(
            "Persisted Mêlée roster implementation. Existing tournaments remain "
            "legacy-compatible; P4 generation sets assignment_based."
        ),
    )
    shuffle_players_after_round = models.BooleanField(
        default=False,
        help_text="Automatically shuffle players between mêlée teams after each round completes"
    )
    max_participants = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum number of individual players allowed to register (for Mêlée tournaments)"
    )
    max_teams = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Optional maximum number of Teams that may register. Leave blank for no Team limit."
    )
    registration_type = models.CharField(
        max_length=20,
        choices=[
            ("free", "Free"),
            ("voucher", "Voucher Required"),
        ],
        default="free",
        help_text="Whether registrations are free or require a tournament-specific voucher.",
    )
    pregame_countdown_minutes = models.PositiveSmallIntegerField(
        default=3,
        help_text="Duration in minutes of the pre-game 'Find Your Court' countdown shown after match activation (default: 3 minutes)"
    )
    lineup_selection_seconds = models.PositiveIntegerField(
        default=0,
        help_text=(
            "Server-authoritative lineup selection window for every newly "
            "generated Round. Zero freezes valid default lineups immediately."
        ),
    )

    # Advertisement Banner fields
    banner_image = models.ImageField(
        upload_to=tournament_banner_path,
        blank=True,
        null=True,
        help_text="Banner image for advertisement (max 2MB, jpg/png/svg)"
    )
    banner_target_url = models.URLField(
        blank=True,
        null=True,
        help_text="Target URL where banner click should redirect (must be http/https)"
    )
    banner_enabled = models.BooleanField(
        default=False,
        help_text="Enable/disable banner display on tournament overview page"
    )
    banner_alt_text = models.CharField(
        max_length=200,
        blank=True,
        null=True,
        help_text="Alternative text for banner image (for accessibility)"
    )
    
    # Default timer configuration for all matches in this tournament
    default_time_limit_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Default time limit in minutes for all matches in this tournament (optional). Applied automatically when matches are created."
    )

    # Certifying Entity — optional; when set, eligible matches update that entity's Elo ratings
    # in addition to the existing PFC Rating.  Null means the tournament is not certified.
    certifying_entity = models.ForeignKey(
        "cert_ratings.CertifyingEntity",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tournaments",
        help_text="Optional: Certifying Entity whose Elo ratings are updated when this tournament's matches complete.",
    )

    def __str__(self):
        return self.name
    
    def save(self, *args, **kwargs):
        # Independent Games is a non-staged VS format. All ordinary formats
        # retain their existing multi-stage behavior unchanged.
        self.is_multi_stage = (self.format == "multi_stage")
        if sum([self.has_triplets, self.has_doublets, self.has_tete_a_tete]) > 1:
            self.play_format = "mixed"
        elif self.has_triplets:
            self.play_format = "triplets"
        elif self.has_doublets:
            self.play_format = "doublets"
        elif self.has_tete_a_tete:
            self.play_format = "tete_a_tete"
            
        # Initialize match-type defaults while preserving unrelated stored
        # Tournament configuration such as the manual/automatic next-Round flag.
        allowed_configuration = dict(self.allowed_match_types or {})
        if "allowed_match_types" not in allowed_configuration:
            allowed_types = []
            if self.has_triplets:
                allowed_types.append("triplet")
            if self.has_doublets:
                allowed_types.append("doublet")
            if self.has_tete_a_tete:
                allowed_types.append("tete_a_tete")
            allowed_configuration["allowed_match_types"] = allowed_types
        if "allow_mixed" not in allowed_configuration:
            allowed_configuration["allow_mixed"] = self.play_format == "mixed"
        self.allowed_match_types = allowed_configuration
            
        super().save(*args, **kwargs)

    def automatic_next_round_enabled(self):
        """Return the persisted organiser choice for successor generation.

        ``allowed_match_types`` is the existing per-Tournament configuration
        container.  Keeping this narrowly scoped option there avoids a second
        scheduler or Match state while allowing legacy Tournaments without the
        key to retain their historic automatic behavior.
        """

        return bool((self.allowed_match_types or {}).get("automatic_next_round", True))

    def set_automatic_next_round(self, enabled):
        """Persist the organiser's automatic/manual next-Round preference."""

        configuration = dict(self.allowed_match_types or {})
        configuration["automatic_next_round"] = bool(enabled)
        self.allowed_match_types = configuration

    def generate_matches(self):
        """Generate matches for the tournament (first stage or single stage)."""
        from matches.models import Match # Import locally
        import random
        import math

        # Independent Games matches are directly created as pending Match
        # records when the second VS team registers. They have no generator.
        if self.format == "independent_games":
            logger.info(
                "Skipping generic generation for Independent Games tournament %s; "
                "its pending matches are registration-created.",
                self.pk,
            )
            return 0
        
        if self.is_multi_stage:
            first_stage = self.stages.order_by("stage_number").first()
            if first_stage:
                logger.info(f"Generating matches for first stage ({first_stage.name}) of {self.name}")
                matches_created = first_stage.generate_stage_matches()
                return matches_created if matches_created is not None else 0
            else:
                logger.error(f"Multi-stage tournament {self.name} has no stages defined.")
                return 0

        # --- Single-Stage Logic (Fixed) ---
        # A logical Round Robin Round is derived from its Teams.  Courts only
        # control later activation capacity through the shared lineup allocator.
        if self.format == "round_robin":
            teams_qs = self.tournamentteam_set.filter(
                is_active=True
            ).select_related("team").order_by("team_id", "pk")
            teams = list(teams_qs)
            if len(teams) < 2:
                logger.warning(f"Not enough active teams ({len(teams)}) to generate matches for {self.name}.")
                return 0
            from .round_robin import (
                RoundRobinConfigurationError,
                materialize_round_robin_round,
            )

            try:
                materialized = materialize_round_robin_round(
                    tournament=self,
                    stage=None,
                    teams=teams,
                    round_number=1,
                )
            except RoundRobinConfigurationError as exc:
                logger.error("Cannot generate Round Robin for %s: %s", self.id, exc)
                return 0

            if not materialized.created_matches:
                return 0
            self.automation_status = "idle"
            self.current_round_number = materialized.round.number
            self.save(update_fields=["automation_status", "current_round_number"])
            from tournaments.lineup_lifecycle import open_round_lineup_window
            from tournaments.lineup_clock import wake_lineup_clock

            open_round_lineup_window(materialized.round.id)
            transaction.on_commit(wake_lineup_clock)
            return materialized.match_count

        if not self.courts.exists():
            logger.error(f"No courts assigned to tournament {self.name}. Cannot generate matches.")
            return 0
            
        teams_qs = self.tournamentteam_set.filter(is_active=True).select_related("team")
        teams = list(teams_qs)
        if len(teams) < 2:
            logger.warning(f"Not enough active teams ({len(teams)}) to generate matches for {self.name}.")
            return 0
        
        logger.info(f"Generating matches for single-stage tournament {self.name} (Format: {self.format})")
        
        # Create or get the round for single-stage tournaments
        round_obj, created = Round.objects.get_or_create(
            tournament=self,
            number=1,
            defaults={
                'name': 'Round 1',
                'stage': None,  # Single-stage tournaments don't have stages
                'number_in_stage': 1
            }
        )
        
        if created:
            logger.info(f"Created round: {round_obj}")
        else:
            logger.info(f"Using existing round: {round_obj}")
            # Clear only pending/scheduled matches for this round if regenerating - preserve completed matches
            Match.objects.filter(
                tournament=self, 
                round=round_obj,
                status__in=['pending', 'scheduled']
            ).delete()

        matches_created = 0
        
        if self.format == "knockout":
            # Knockout: create brackets and matches for first round
            random.shuffle(teams)
            num_teams = len(teams)
            
            # Pair teams for first round
            for i in range(0, len(teams) - 1, 2):
                match = Match.objects.create(
                    tournament=self,
                    round=round_obj,
                    team1=teams[i].team,
                    team2=teams[i + 1].team,
                    status="pending",
                    time_limit_minutes=self.default_time_limit_minutes
                )
                matches_created += 1
                logger.debug(f"Created match: {teams[i].team} vs {teams[i + 1].team}")
                
            # Persist the bye using the existing TournamentTeam field.
            TournamentTeam.objects.filter(tournament=self, received_bye_in_round=round_obj.number).update(received_bye_in_round=None)
            if len(teams) % 2 == 1:
                bye_team = teams[-1]
                bye_team.received_bye_in_round = round_obj.number
                bye_team.save(update_fields=["received_bye_in_round"])
                logger.info(f"{bye_team.team} advances with a bye")
                
        elif self.format == "swiss" or self.format == "smart_swiss":
            # Swiss system: pair teams randomly for first round
            # Both regular Swiss and Smart Swiss use random pairing for round 1
            teams_copy = teams.copy()
            random.shuffle(teams_copy)
            
            for i in range(0, len(teams_copy) - 1, 2):
                match = Match.objects.create(
                    tournament=self,
                    round=round_obj,
                    team1=teams_copy[i].team,
                    team2=teams_copy[i + 1].team,
                    status="pending",
                    time_limit_minutes=self.default_time_limit_minutes
                )
                matches_created += 1
                logger.debug(f"Created match: {teams_copy[i].team} vs {teams_copy[i + 1].team}")
                
            # Handle odd number of teams (bye)
            if len(teams_copy) % 2 == 1:
                bye_team = teams_copy[-1]
                bye_team.received_bye_in_round = 1
                bye_team.save()
                logger.info(f"{bye_team.team} receives a bye")
                
        elif self.format == "wtf":
            # WTF system: pair teams randomly for first round
            # WTF uses random pairing for round 1, then πετΑ Index-based pairing
            teams_copy = teams.copy()
            random.shuffle(teams_copy)
            
            for i in range(0, len(teams_copy) - 1, 2):
                match = Match.objects.create(
                    tournament=self,
                    round=round_obj,
                    team1=teams_copy[i].team,
                    team2=teams_copy[i + 1].team,
                    status="pending",
                    time_limit_minutes=self.default_time_limit_minutes
                )
                matches_created += 1
                logger.debug(f"Created WTF match: {teams_copy[i].team} vs {teams_copy[i + 1].team}")
                
            # Handle odd number of teams (bye)
            if len(teams_copy) % 2 == 1:
                bye_team = teams_copy[-1]
                bye_team.received_bye_in_round = 1
                bye_team.save()
                logger.info(f"{bye_team.team} receives a bye")
        else:
            logger.error(f"Unknown tournament format '{self.format}'")
            return 0
            
        logger.info(f"Created {matches_created} matches for {self.name}")
        
        # Set tournament status and current round number
        self.automation_status = "idle"
        if matches_created > 0 and not self.current_round_number:
            self.current_round_number = 1
            logger.info(f"Set current_round_number to 1 for {self.name}")
        self.save()

        if matches_created:
            # Every newly generated Round follows the same server-owned lineup
            # lifecycle, including the legacy single-stage generators.
            from tournaments.lineup_lifecycle import open_round_lineup_window
            from tournaments.lineup_clock import wake_lineup_clock

            open_round_lineup_window(round_obj.id)
            transaction.on_commit(wake_lineup_clock)
        
        # Return the number of matches created for admin feedback
        return matches_created

    @transaction.atomic
    def generate_melee_teams(self, algorithm='random'):
        """
        Generate teams automatically from individual Mêlée player registrations.
        
        Args:
            algorithm (str): Team generation algorithm to use
                - 'random': Random assignment (default)
                - 'balanced': Balance teams by skill level
                - 'snake_draft': Snake draft style assignment
        """
        # Serialize generation for this tournament so a concurrent start cannot
        # create a second legacy projection before the P2 writer checks whether
        # the corresponding immutable assignment roster already exists.
        Tournament.objects.select_for_update().get(pk=self.pk)
        self.refresh_from_db()

        if not self.is_melee:
            raise ValueError("Tournament is not configured for Mêlée mode")

        algorithm = str(algorithm or self.MELEE_TEAM_ALGORITHM_RANDOM).strip().lower()
        if algorithm not in {
            self.MELEE_TEAM_ALGORITHM_RANDOM,
            self.MELEE_TEAM_ALGORITHM_BALANCED,
            self.MELEE_TEAM_ALGORITHM_SNAKE_DRAFT,
        }:
            logger.warning(
                "Unknown Mêlée generation algorithm %r for tournament %s; "
                "using random.",
                algorithm,
                self.pk,
            )
            algorithm = self.MELEE_TEAM_ALGORITHM_RANDOM
        
        # Check if teams have already been generated
        if self.melee_teams_generated:
            logger.warning(f"Teams already generated for tournament {self.name}")
            return 0
        
        from community.entry_services import verify_paid_roster
        verify_paid_roster(self)
        from community.checkin_services import prepare_checked_roster, close_checked_roster
        attendance = prepare_checked_roster(self)

        # Clear any existing mêlée teams for this tournament to prevent duplicates
        self._clear_existing_melee_teams()
        
        # Get only this tournament's registered Mêlée players, including the
        # Player/Profile data used by balanced and Snake Draft generation.
        # This keeps generation independent of the total platform population
        # and avoids one profile query per registered player.
        melee_players = list(
            self.melee_players.select_related(
                'player', 'player__profile', 'assigned_team'
            ).all()
        )
        
        if not melee_players:
            logger.warning(f"No players registered for Mêlée tournament {self.name}")
            return 0
        
        # Determine team size based on play format
        if self.melee_format == 'tete_a_tete':
            team_size = 1
        elif self.melee_format == 'doublets':
            team_size = 2
        elif self.melee_format == 'triplets':
            team_size = 3
        else:
            team_size = 2  # default to doublets
        
        # Check if we have enough players
        if len(melee_players) < team_size:
            logger.error(f"Not enough players ({len(melee_players)}) for team size {team_size}")
            return 0
        
        # One frozen PETA rating snapshot per entrant, before the first draft.
        if self.certifying_entity_id and self.certifying_entity.rating_system == "peta_algorithm":
            from cert_ratings.peta_service import freeze_peta_entries
            freeze_peta_entries(self, melee_players)

        # P4 must be persisted before any temporary competition Team is created
        # so a rollback-safe cleanup never mistakes this new flow for a legacy
        # transfer lifecycle. The outer atomic generation transaction reverts
        # it if any following assignment write fails.
        self.melee_roster_mode = self.MELEE_ROSTER_MODE_ASSIGNMENT
        self.melee_team_algorithm = algorithm
        self.save(update_fields=['melee_roster_mode', 'melee_team_algorithm'])

        # Generate teams based on algorithm
        if algorithm == self.MELEE_TEAM_ALGORITHM_BALANCED:
            teams_created = self._generate_balanced_teams(melee_players, team_size)
        elif algorithm == self.MELEE_TEAM_ALGORITHM_SNAKE_DRAFT:
            teams_created = self._generate_snake_draft_teams(melee_players, team_size)
        else:  # default to random
            teams_created = self._generate_random_teams(melee_players, team_size)
        
        if attendance and not teams_created:
            raise ValueError('No teams generated; check-in remains open')
        close_checked_roster(attendance)

        # Mark Teams as generated after their assignment state is prepared.
        self.melee_teams_generated = True
        self.save(update_fields=['melee_teams_generated'])

        # P4 assignment write. The initial Round roster exists before Match
        # consumers run, while Player.team remains the Player's normal Team.
        from tournaments.melee_assignments import MeleeRoundAssignmentWriter
        initial_round = MeleeRoundAssignmentWriter.initial_round_for_generation(
            tournament=self,
        )
        if initial_round is None:
            raise ValueError(
                "Mêlée generation requires a concrete first Round before teams can be used."
            )
        initial_individual_bye_player_ids = set()
        if (
            algorithm == self.MELEE_TEAM_ALGORITHM_SNAKE_DRAFT
            and self.melee_format == 'doublets'
            and len(melee_players) % 4 in {1, 3}
        ):
            # Initial Snake Draft still forms complete Teams by rating. Its
            # unteamed doubles remainder is an intentional individual missed
            # round, not a waitlist or a missing roster record.
            initial_individual_bye_player_ids = {
                melee_player.player_id
                for melee_player in melee_players
                if not melee_player.assigned_team_id
            }
        assignment_rows = (
            MeleeRoundAssignmentWriter.write_current_generation_assignments(
                tournament=self,
                round=initial_round,
                individual_bye_player_ids=initial_individual_bye_player_ids,
            )
        )
        logger.info(
            "Wrote %s explicit Mêlée assignment row(s) for tournament %s, round %s.",
            len(assignment_rows),
            self.pk,
            initial_round.pk,
        )
        # Record partnerships from the immutable concrete Round roster.
        from tournaments.partnership_models import MeleePartnership
        partnerships_created = MeleePartnership.record_partnerships_for_round(
            self,
            round_obj=initial_round,
        )
        logger.info(
            "Recorded %s partnerships for exact Mêlée Round %s",
            partnerships_created,
            initial_round.pk,
        )
        
        # Initialize player stats for the tournament
        from tournaments.melee_stats_updater import initialize_melee_player_stats
        stats_created = initialize_melee_player_stats(self)
        logger.info(f"Initialized stats for {stats_created} players")
        
        # Presence is a tournament-level event, not a per-Match side effect.
        # Run after commit so no presence is published for rolled-back teams.
        if teams_created > 0:
            from tournaments.melee_presence import register_melee_tournament_presence
            transaction.on_commit(
                lambda tournament_id=self.pk: register_melee_tournament_presence(tournament_id),
                robust=True,
            )

        logger.info(f"Generated {teams_created} Mêlée teams for tournament {self.name} using {algorithm} algorithm")
        return teams_created

    def _clear_existing_melee_teams(self):
        """Clear only unreferenced setup residue before a new generation."""
        from tournaments.melee_lifecycle import (
            delete_unreferenced_temporary_teams,
            restore_legacy_transferred_melee_players,
        )

        # A true pre-P4 transfer still needs recovery before any cleanup.
        restore_legacy_transferred_melee_players(self)
        deleted_count, retained_count = delete_unreferenced_temporary_teams(self)
        if retained_count:
            raise ValueError(
                "Cannot regenerate Mêlée teams while temporary Team history is retained."
            )
        if deleted_count:
            logger.info("Deleted %s unreferenced Mêlée setup team(s)", deleted_count)

    def _generate_random_teams(self, melee_players, team_size):
        """Generate teams using random assignment"""
        import random
        random.shuffle(melee_players)
        
        teams_created = 0
        current_team_players = []
        
        for melee_player in melee_players:
            current_team_players.append(melee_player)
            
            # Create team when we have enough players
            if len(current_team_players) == team_size:
                team_name = f"Mêlée Team {teams_created + 1}"
                team = self._create_team_from_players(current_team_players, team_name)
                teams_created += 1
                current_team_players = []
                
                logger.info(f"Created random Mêlée team: {team_name}")
        
        # Handle remaining players (if any)
        if current_team_players:
            logger.warning(f"{len(current_team_players)} players left over and not assigned to teams")
        
        return teams_created
    
    def _generate_balanced_teams(self, melee_players, team_size):
        """Generate teams balanced by skill level and rating"""
        # Get player ratings and skill levels
        player_data = []
        for mp in melee_players:
            try:
                profile = mp.player.profile
                rating = profile.value
                skill_level = profile.skill_level
            except:
                # Default values if profile doesn't exist
                rating = 100.0
                skill_level = 1
            
            player_data.append({
                'melee_player': mp,
                'rating': rating,
                'skill_level': skill_level
            })
        
        # Sort players by rating (descending)
        player_data.sort(key=lambda x: x['rating'], reverse=True)
        
        # Calculate number of complete teams
        num_teams = len(melee_players) // team_size
        teams = [[] for _ in range(num_teams)]
        
        # Distribute players to balance team strength
        for i, player in enumerate(player_data[:num_teams * team_size]):
            team_index = i % num_teams
            teams[team_index].append(player['melee_player'])
        
        # Create teams
        teams_created = 0
        for i, team_players in enumerate(teams):
            if len(team_players) == team_size:
                team_name = f"Mêlée Team {i + 1}"
                team = self._create_team_from_players(team_players, team_name)
                teams_created += 1
                
                # Calculate team average rating for logging
                avg_rating = sum(pd['rating'] for pd in player_data if pd['melee_player'] in team_players) / team_size
                logger.info(f"Created balanced Mêlée team: {team_name} (avg rating: {avg_rating:.1f})")
        
        # Handle remaining players
        remaining = len(melee_players) % team_size
        if remaining > 0:
            logger.warning(f"{remaining} players left over and not assigned to teams")
        
        return teams_created
    
    def _generate_snake_draft_teams(self, melee_players, team_size):
        """Generate teams using snake draft algorithm"""
        # Certified PETA first round uses protected PETA entry values.
        peta_values = {}
        if self.certifying_entity_id and self.certifying_entity.rating_system == "peta_algorithm":
            from cert_ratings.peta_service import peta_entry_ratings
            peta_values = peta_entry_ratings(self)
        # Get player ratings
        player_data = []
        for mp in melee_players:
            try:
                rating = mp.player.profile.value
            except:
                rating = 100.0
            rating = peta_values.get(mp.player_id, rating)

            player_data.append({
                'melee_player': mp,
                'rating': rating
            })
        
        # Sort players by rating (descending)
        player_data.sort(key=lambda x: (-x['rating'], x['melee_player'].player_id))
        
        # Calculate number of complete teams
        num_teams = len(melee_players) // team_size
        teams = [[] for _ in range(num_teams)]
        
        # Snake draft assignment
        for round_num in range(team_size):
            for team_index in range(num_teams):
                player_index = round_num * num_teams + team_index
                if player_index < len(player_data):
                    # Reverse direction on odd rounds (snake pattern)
                    if round_num % 2 == 1:
                        actual_team_index = num_teams - 1 - team_index
                    else:
                        actual_team_index = team_index
                    
                    teams[actual_team_index].append(player_data[player_index]['melee_player'])
        
        # Create teams
        teams_created = 0
        for i, team_players in enumerate(teams):
            if len(team_players) == team_size:
                team_name = f"Mêlée Team {i + 1}"
                team = self._create_team_from_players(team_players, team_name)
                teams_created += 1
                
                # Calculate team average rating for logging
                avg_rating = sum(pd['rating'] for pd in player_data if pd['melee_player'] in team_players) / team_size
                logger.info(f"Created snake draft Mêlée team: {team_name} (avg rating: {avg_rating:.1f})")
        
        # Handle remaining players
        remaining = len(melee_players) % team_size
        if remaining > 0:
            logger.warning(f"{remaining} players left over and not assigned to teams")
        
        return teams_created
    
    def _create_team_from_players(self, melee_players, team_name):
        """Helper method to create a team from a list of MeleePlayer objects"""
        from teams.models import Team
        
        # For tete_a_tete (single-player teams), use the player's name as the team name
        if len(melee_players) == 1:
            team_name = melee_players[0].player.name
        
        # Create the mêlée team for tournament purposes, flagged as temporary
        from django.db import IntegrityError
        from teams.models import generate_pin

        for attempt in range(10):
            pin = generate_pin()
            try:
                with transaction.atomic():
                    team = Team.objects.create(name=team_name, is_tournament_temp=True, pin=pin)
                break
            except IntegrityError as exc:
                cause = exc.__cause__
                constraint = getattr(getattr(cause, "diag", None), "constraint_name", None)
                pin_collision = constraint == "teams_team_pin_key" or (
                    constraint is None and "UNIQUE constraint failed: teams_team.pin" in str(exc)
                )
                if not pin_collision or attempt == 9:
                    raise
        
        # P4 creates only a temporary competition container. A Player's normal
        # affiliation is never transferred; current tournament state lives on
        # MeleePlayer and exact Round state is written immediately afterward.
        for mp in melee_players:
            original_player = mp.player
            
            # Update tournament-level Mêlée state only.
            mp.assigned_team = team
            mp.save(update_fields=['assigned_team'])
            
            logger.info(
                "Assigned player %s to Mêlée competition Team %s without "
                "changing Player.team %s",
                original_player.name,
                team_name,
                original_player.team_id,
            )
            
        # Add team to tournament
        TournamentTeam.objects.create(tournament=self, team=team)
        
        return team

    def restore_melee_players_to_original_teams(self):
        """Restore only pre-P4 Players actually transferred to temp Teams.

        P4 Mêlée tournaments retain Player.team throughout their lifecycle, so
        this method is a safe no-op for new assignment-based tournaments.
        """
        if not self.is_melee:
            logger.warning(f"Tournament {self.name} is not a mêlée tournament")
            return 0

        from tournaments.melee_lifecycle import restore_legacy_transferred_melee_players
        restored_count = restore_legacy_transferred_melee_players(self)
        
        logger.info(f"Restored {restored_count} players to their original teams for tournament {self.name}")
        return restored_count

    def is_tournament_complete(self):
        """Check if the tournament is complete (all matches finished)"""
        from matches.models import Match
        
        # Check if there are any pending or active matches
        pending_matches = Match.objects.filter(
            tournament=self,
            status__in=['pending', 'pending_verification', 'active', 'waiting_validation']
        ).count()
        
        # Tournament is complete if no pending matches exist
        return pending_matches == 0

    def auto_restore_players_on_completion(self):
        """Finish legacy restoration or P4 transient session context safely."""
        if self.is_melee and self.is_tournament_complete():
            restored_count = self.restore_melee_players_to_original_teams()
            if restored_count > 0:
                logger.info(f"Auto-restored {restored_count} players for completed tournament {self.name}")
            return restored_count
        return 0

    def advance_to_next_stage(self, *, _allow_processing=False):
        """
        Advance a completed Multi-Stage Stage through one authoritative,
        format-independent qualifier handoff.

        The completed Stage determines qualified TournamentTeams.  The already
        configured next Stage determines how those teams play.
        """
        if self.format == "independent_games":
            return False, 0, self.is_tournament_complete()
        if self.format != "multi_stage":
            return False, 0, False
        if self.automation_status != "idle" and not (
            _allow_processing and self.automation_status == "processing"
        ):
            logger.warning(
                "Tournament %s automation is not idle (status: %s)",
                self.name,
                self.automation_status,
            )
            return False, 0, False

        from django.db import transaction
        from matches.models import Match

        try:
            with transaction.atomic():
                self.automation_status = "processing"
                self.save(update_fields=["automation_status"])

                current_stage = self._get_current_stage()
                if not current_stage or not self._is_stage_complete(current_stage):
                    self.automation_status = "idle"
                    self.save(update_fields=["automation_status"])
                    return False, 0, False

                next_stage = self.stages.filter(
                    stage_number=current_stage.stage_number + 1
                ).first()
                if not next_stage:
                    current_stage.progression_message = (
                        "No next Stage is configured. Configure a next Stage before progression."
                    )
                    current_stage.save(update_fields=["progression_message"])
                    self.automation_status = "idle"
                    self.save(update_fields=["automation_status"])
                    logger.warning(
                        "Stage %s completed but Tournament %s has no configured next Stage",
                        current_stage.stage_number,
                        self.id,
                    )
                    return False, 0, False

                if next_stage.format == "poule":
                    current_stage.progression_message = (
                        "Pool → Pool progression is not currently supported."
                    )
                    current_stage.save(update_fields=["progression_message"])
                    self.automation_status = "idle"
                    self.save(update_fields=["automation_status"])
                    logger.warning(
                        "Blocked unsupported Pool-to-Pool progression for Tournament %s",
                        self.id,
                    )
                    return False, 0, False

                next_stage_matches_exist = Match.objects.filter(
                    tournament=self,
                    round__stage=next_stage,
                ).exists()
                next_stage_has_teams = self.tournamentteam_set.filter(
                    is_active=True,
                    current_stage_number=next_stage.stage_number,
                ).exists()
                if next_stage_matches_exist or next_stage_has_teams:
                    # Idempotency: once the next Stage is initialized, never
                    # move teams or generate its matches a second time.
                    self.automation_status = "idle"
                    self.save(update_fields=["automation_status"])
                    logger.info(
                        "Next Stage %s is already initialized for Tournament %s; skipping repeat progression",
                        next_stage.stage_number,
                        self.id,
                    )
                    return True, 0, False

                qualifiers = self.resolve_stage_qualifiers(current_stage)
                if len(qualifiers) < 2:
                    current_stage.progression_message = (
                        "Fewer than two teams qualified; next Stage was not generated."
                    )
                    current_stage.save(update_fields=["progression_message"])
                    self.automation_status = "idle"
                    self.save(update_fields=["automation_status"])
                    logger.warning(
                        "Stage %s in Tournament %s produced fewer than two qualifiers",
                        current_stage.stage_number,
                        self.id,
                    )
                    return False, 0, False

                qualifier_ids = [qualifier.id for qualifier in qualifiers]
                current_stage_teams = self.tournamentteam_set.filter(
                    is_active=True,
                    current_stage_number=current_stage.stage_number,
                )
                current_stage_teams.exclude(id__in=qualifier_ids).update(is_active=False)
                self.tournamentteam_set.filter(id__in=qualifier_ids).update(
                    current_stage_number=next_stage.stage_number,
                    is_active=True,
                )

                current_stage.is_complete = True
                current_stage.progression_message = (
                    f"Advanced {len(qualifiers)} qualified teams to Stage {next_stage.stage_number}."
                )
                current_stage.save(update_fields=["is_complete", "progression_message"])

                matches_created = next_stage.generate_stage_matches()
                if matches_created <= 0:
                    # The team movement is part of the configured handoff.  Do
                    # not invent a fallback format or direct winner pairing.
                    current_stage.progression_message = (
                        f"Qualified teams moved to Stage {next_stage.stage_number}, "
                        "but its configured generator created no matches."
                    )
                    current_stage.save(update_fields=["progression_message"])
                    self.automation_status = "idle"
                    self.save(update_fields=["automation_status"])
                    return False, 0, False

                self.current_round_number = next_stage.rounds.order_by("-number").first().number
                self.automation_status = "idle"
                self.save(update_fields=["current_round_number", "automation_status"])
                logger.info(
                    "Advanced Tournament %s from Stage %s to configured Stage %s; generated %s matches",
                    self.id,
                    current_stage.stage_number,
                    next_stage.stage_number,
                    matches_created,
                )
                return True, matches_created, False
        except Exception as exc:
            logger.exception("Error advancing Tournament %s to next Stage: %s", self.id, exc)
            self.automation_status = "error"
            self.save(update_fields=["automation_status"])
            return False, 0, False

    def _get_qualifying_team_ids(self, stage):
        """Helper function to determine qualifying teams from a completed stage."""
        # This method is replaced by _get_stage_winners
        pass
    
    def _get_current_stage(self):
        """Get the current stage being played."""
        if not self.is_multi_stage:
            return None
        # Get the highest stage number that has rounds with matches
        return self.stages.filter(rounds__matches__isnull=False).order_by('-stage_number').first()
    
    def _is_stage_complete(self, stage):
        """Check if all required rounds in a stage are completed."""
        # FIXED: Check if all required rounds exist and are complete, not just matches
        
        required_rounds = stage.num_rounds_in_stage
        logger.info(f"Checking stage {stage.stage_number} completion: requires {required_rounds} rounds")
        
        # Count completed rounds in this stage
        completed_rounds = 0
        for round_num in range(1, required_rounds + 1):
            try:
                # Import Round here to avoid circular imports
                from tournaments.models import Round
                round_obj = Round.objects.get(stage=stage, number_in_stage=round_num)
                if round_obj.is_complete:
                    completed_rounds += 1
                    logger.debug(f"Round {round_num} in stage {stage.stage_number} is complete")
                else:
                    logger.debug(f"Round {round_num} in stage {stage.stage_number} is not complete")
                    break  # If any round is incomplete, stage is not complete
            except Round.DoesNotExist:
                logger.debug(f"Round {round_num} in stage {stage.stage_number} does not exist yet")
                break  # If round doesn't exist, stage is not complete
        
        is_complete = completed_rounds >= required_rounds
        logger.info(f"Stage {stage.stage_number} completion check: {completed_rounds}/{required_rounds} rounds complete = {is_complete}")
        return is_complete
    
    def resolve_stage_qualifiers(self, stage):
        """
        Return the ordered, unique TournamentTeam records qualified from a
        completed Stage.  The current Stage decides who qualifies; callers
        must let the already-configured next Stage decide how they play.
        """
        from tournaments.models import TournamentTeam

        stage_teams = {
            tournament_team.team_id: tournament_team
            for tournament_team in self.tournamentteam_set.filter(
                is_active=True,
                current_stage_number=stage.stage_number,
            ).select_related("team")
        }

        if stage.format == "poule":
            qualifiers = []
            seen_team_ids = set()
            for poule in stage.poules.order_by("name", "id"):
                # get_standings() is the sole Pool ranking source.  A smaller
                # Pool simply contributes the teams it has, up to its own cap.
                for standing in poule.get_standings()[:poule.max_qualifiers]:
                    team = standing["team"]
                    if team.id in seen_team_ids:
                        continue
                    tournament_team = stage_teams.get(team.id)
                    if tournament_team:
                        qualifiers.append(tournament_team)
                        seen_team_ids.add(team.id)
            logger.info(
                "Pool stage %s qualified %s unique teams from final Pool standings",
                stage.stage_number,
                len(qualifiers),
            )
            return qualifiers

        # Preserve existing non-Pool qualification behavior while giving both
        # progression entry points the same TournamentTeam return shape.
        qualifiers = []
        seen_team_ids = set()
        for team in self._get_stage_winners(stage):
            if team.id in seen_team_ids:
                continue
            tournament_team = stage_teams.get(team.id)
            if tournament_team:
                qualifiers.append(tournament_team)
                seen_team_ids.add(team.id)
        return qualifiers

    def _get_stage_winners(self, stage):
        """Get qualifying teams from a completed stage based on stage format."""
        from matches.models import Match
        
        if stage.format == "swiss":
            # For Swiss tournaments, get top teams based on Swiss points and rankings
            logger.info(f"Getting Swiss qualifiers for stage {stage.stage_number} (format: {stage.format})")
            
            # Get all teams in this stage, ordered by Swiss points
            stage_teams = self.tournamentteam_set.filter(
                is_active=True,
                current_stage_number=stage.stage_number
            ).order_by("-swiss_points", "-buchholz_score", "id")
            
            # Get the top qualifying teams based on num_qualifiers
            num_qualifiers = stage.num_qualifiers
            if num_qualifiers <= 0:
                # If num_qualifiers is 0 or negative, take all teams (for final stage)
                qualifiers = [tt.team for tt in stage_teams]
            else:
                # Take the top N teams
                qualifiers = [tt.team for tt in stage_teams[:num_qualifiers]]
            
            logger.info(f"Swiss stage {stage.stage_number}: {len(qualifiers)} teams qualify out of {len(stage_teams)} total")
            return qualifiers
            
        elif stage.format == "round_robin":
            # For round robin tournaments, calculate standings based on wins and points
            logger.info(f"Getting round robin qualifiers for stage {stage.stage_number} (format: {stage.format})")
            
            # Calculate team standings from match results
            teams_stats = {}
            stage_matches = Match.objects.filter(round__stage=stage, status="completed")
            
            # Initialize all teams in this stage
            stage_teams = self.tournamentteam_set.filter(
                is_active=True,
                current_stage_number=stage.stage_number
            )
            for tt in stage_teams:
                teams_stats[tt.team.id] = {
                    'team': tt.team,
                    'wins': 0,
                    'losses': 0,
                    'points_for': 0,
                    'points_against': 0
                }
            
            # Calculate stats from matches
            for match in stage_matches:
                if match.team1.id in teams_stats and match.team2.id in teams_stats:
                    teams_stats[match.team1.id]['points_for'] += match.team1_score
                    teams_stats[match.team1.id]['points_against'] += match.team2_score
                    teams_stats[match.team2.id]['points_for'] += match.team2_score
                    teams_stats[match.team2.id]['points_against'] += match.team1_score
                    
                    if match.team1_score > match.team2_score:
                        teams_stats[match.team1.id]['wins'] += 1
                        teams_stats[match.team2.id]['losses'] += 1
                    else:
                        teams_stats[match.team2.id]['wins'] += 1
                        teams_stats[match.team1.id]['losses'] += 1
            
            # Sort teams by wins (descending), then by points difference (descending)
            sorted_teams = sorted(
                teams_stats.values(),
                key=lambda x: (x['wins'], x['points_for'] - x['points_against'], x['points_for']),
                reverse=True
            )
            
            # Get the top qualifying teams based on num_qualifiers
            num_qualifiers = stage.num_qualifiers
            if num_qualifiers <= 0:
                # If num_qualifiers is 0 or negative, take all teams (for final stage)
                qualifiers = [team_stat['team'] for team_stat in sorted_teams]
            else:
                # Take the top N teams
                qualifiers = [team_stat['team'] for team_stat in sorted_teams[:num_qualifiers]]
            
            logger.info(f"Round robin stage {stage.stage_number}: {len(qualifiers)} teams qualify out of {len(sorted_teams)} total")
            for i, team in enumerate(qualifiers, 1):
                logger.info(f"  {i}. {team.name}")
            
            return qualifiers
            
        else:
            # For knockout and other formats, get match winners
            logger.info(f"Getting match winners for stage {stage.stage_number} (format: {stage.format})")
            winners = []
            stage_matches = Match.objects.filter(round__stage=stage, status="completed")
            for match in stage_matches:
                if match.winner:
                    winners.append(match.winner)
            
            logger.info(f"Stage {stage.stage_number}: {len(winners)} match winners found")
            return winners
    
    def _create_next_stage(self, winners, stage_number):
        """
        Legacy compatibility hook.

        Multi-Stage progression no longer creates a replacement Stage or pairs
        plain winner Teams directly.  It always uses the already configured
        next Stage through advance_to_next_stage().
        """
        logger.warning(
            "Legacy _create_next_stage called for Tournament %s; direct winner pairing is disabled.",
            self.id,
        )
        return 0

    def _get_next_round_number(self):
        """Get the next available round number for the tournament."""
        last_round = self.rounds.order_by('-number').first()
        return (last_round.number + 1) if last_round else 1

    # === KNOCKOUT TOURNAMENT AUTOMATION ===
    
    def check_and_advance_knockout_round(self):
        """
        Check if current knockout round is complete and advance to next round.
        This method is safe to call multiple times - it only acts when needed.
        Returns: (advanced: bool, matches_created: int, tournament_complete: bool)
        """
        if self.format != "knockout":
            return False, 0, False
            
        if self.automation_status != "idle":
            logger.info(f"Tournament {self.name} automation is not idle (status: {self.automation_status})")
            return False, 0, False
            
        try:
            self.automation_status = "processing"
            self.save()
            
            current_round = self._get_current_knockout_round()
            if not current_round:
                logger.error(f"No current round found for knockout tournament {self.name}")
                self.automation_status = "idle"
                self.save()
                return False, 0, False
                
            # Check if current round is complete
            if not self._is_knockout_round_complete(current_round):
                logger.info(f"Round {current_round.number} is not yet complete")
                self.automation_status = "idle"
                self.save()
                return False, 0, False
                
            logger.info(f"Round {current_round.number} is complete! Advancing to next round...")
            
            # Get winners from current round
            winners = self._get_round_winners(current_round)
            logger.info(f"Winners from round {current_round.number}: {[w.name for w in winners]}")
            
            # Check if tournament is complete (only 1 winner left)
            if len(winners) == 1:
                self._complete_knockout_tournament(winners[0])
                self.automation_status = "completed"
                self.save()
                logger.info(f"Tournament {self.name} completed! Champion: {winners[0].name}")
                return True, 0, True
                
            # Create next round and matches
            matches_created = self._create_next_knockout_round(winners)
            
            self.automation_status = "idle"
            self.save()
            logger.info(f"Advanced to next round with {matches_created} new matches")
            return True, matches_created, False
            
        except Exception as e:
            logger.error(f"Error in knockout advancement: {e}")
            self.automation_status = "error"
            self.save()
            return False, 0, False
    
    def _get_current_knockout_round(self):
        """Get the current active round for knockout tournament."""
        if self.is_multi_stage:
            # For multi-stage knockout, get current stage's current round
            current_stage = self.stages.filter(is_active=True).first()
            if current_stage:
                return current_stage.rounds.order_by('-number').first()
        else:
            # For single-stage knockout, get the highest numbered round
            return self.rounds.order_by('-number').first()
        return None
    
    def _is_knockout_round_complete(self, round_obj):
        """Check if all matches in a knockout round are completed."""
        round_matches = round_obj.matches.all()
        if not round_matches.exists():
            return False
            
        # All matches must be completed and have winners
        for match in round_matches:
            if match.status != "completed" or not match.winner:
                return False
        return True
    
    def _get_round_winners(self, round_obj):
        """Get all winners from a completed round."""
        winners = []
        for match in round_obj.matches.filter(status="completed"):
            if match.winner:
                winners.append(match.winner)
        winner_ids = {team.pk for team in winners}
        for entry in TournamentTeam.objects.filter(tournament=self, received_bye_in_round=round_obj.number).select_related("team"):
            if entry.team_id not in winner_ids:
                winners.append(entry.team)
                winner_ids.add(entry.team_id)
        return winners
    
    def _create_next_knockout_round(self, winners):
        """Create the next knockout round with the given winners."""
        from matches.models import Match
        
        current_round = self._get_current_knockout_round()
        next_round_number = current_round.number + 1
        
        # Create next round
        if self.is_multi_stage:
            current_stage = self.stages.filter(is_active=True).first()
            next_round = Round.objects.create(
                tournament=self,
                stage=current_stage,
                number=next_round_number,
                name=f"Round {next_round_number}"
            )
        else:
            next_round = Round.objects.create(
                tournament=self,
                number=next_round_number,
                name=f"Round {next_round_number}"
            )
        
        # Create matches for next round
        matches_created = 0
        random.shuffle(winners)  # Randomize pairings
        
        for i in range(0, len(winners) - 1, 2):
            match = Match.objects.create(
                tournament=self,
                stage=next_round.stage if next_round.stage else None,
                round=next_round,
                team1=winners[i],
                team2=winners[i + 1],
                status="pending",
                time_limit_minutes=self.default_time_limit_minutes
            )
            matches_created += 1
            logger.debug(f"Created next round match: {winners[i].name} vs {winners[i + 1].name}")
        
        # Handle odd number of winners (bye)
        if len(winners) % 2 == 1:
            bye_team = winners[-1]
            logger.debug(f"{bye_team.name} receives a bye to the following round")
            TournamentTeam.objects.filter(tournament=self, team=bye_team).update(
                received_bye_in_round=next_round.number
            )
        
        # Update tournament current round
        self.current_round_number = next_round_number
        self.save()

        if matches_created:
            from tournaments.lineup_lifecycle import open_round_lineup_window
            from tournaments.lineup_clock import wake_lineup_clock

            open_round_lineup_window(next_round.id)
            transaction.on_commit(wake_lineup_clock)

        return matches_created
    
    def _complete_knockout_tournament(self, champion):
        """Mark the knockout tournament as complete with the given champion."""
        logger.info(f"Tournament {self.name} completed! Champion: {champion.name}")
        # You could add a champion field to Tournament model if needed
        # self.champion = champion
        from tournaments.completion import finalize_tournament_state

        finalize_tournament_state(self)


class PlayerTournamentHistory(models.Model):
    """One immutable, activation-onward participation snapshot per tournament.

    This record intentionally stores the actual historical match-side data at
    tournament finalization. It never resolves a player's participation through
    the mutable ``Player.team`` affiliation.
    """

    player = models.ForeignKey(
        'teams.Player',
        on_delete=models.CASCADE,
        related_name='tournament_history_entries',
    )
    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name='player_history_entries',
    )
    tournament_name = models.CharField(max_length=100)
    tournament_date = models.DateField(null=True, blank=True)
    tournament_format = models.CharField(max_length=80, blank=True)
    represented_teams = models.JSONField(
        default=list,
        blank=True,
        help_text='Exact Teams represented in completed tournament Matches.',
    )
    matches_played = models.PositiveIntegerField(default=0)
    wins = models.PositiveIntegerField(default=0)
    losses = models.PositiveIntegerField(default=0)
    points_scored = models.IntegerField(null=True, blank=True)
    points_against = models.IntegerField(null=True, blank=True)
    rating_change = models.DecimalField(
        max_digits=9,
        decimal_places=2,
        null=True,
        blank=True,
        help_text='Recorded PFC rating changes linked to this tournament only.',
    )
    # Immutable finishing placement for individual Mêlée (never live rating).
    melee_final_rank = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Official frozen individual Mêlée place at finalization.',
    )
    melee_final_rating = models.DecimalField(
        max_digits=9, decimal_places=2, null=True, blank=True,
        help_text='Tournament-only finish rating, frozen with placement.',
    )
    finalized_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['player', 'tournament'],
                name='unique_player_tournament_history_entry',
            )
        ]
        ordering = ['-tournament_date', '-tournament_id']
        verbose_name = 'Player tournament history'
        verbose_name_plural = 'Player tournament history'

    def __str__(self):
        return f'{self.player.name} — {self.tournament_name}'


class PlayerTournamentAchievement(models.Model):
    """A permanent player-level achievement earned in one final tournament."""

    MEDAL_GOLD = 'medal_gold'
    MEDAL_SILVER = 'medal_silver'
    MEDAL_BRONZE = 'medal_bronze'
    MOST_IMPROVED = 'most_improved'
    WIN_STREAK = 'win_streak'
    TOP_SCORER = 'top_scorer'
    BEST_WIN_RATE = 'best_win_rate'
    AWARD_TYPE_CHOICES = [
        (MEDAL_GOLD, 'Gold medal'),
        (MEDAL_SILVER, 'Silver medal'),
        (MEDAL_BRONZE, 'Bronze medal'),
        (MOST_IMPROVED, 'Most Improved'),
        (WIN_STREAK, 'Win Streak'),
        (TOP_SCORER, 'Top Scorer'),
        (BEST_WIN_RATE, 'Best Win Rate'),
    ]

    player = models.ForeignKey(
        'teams.Player',
        on_delete=models.CASCADE,
        related_name='tournament_achievements',
    )
    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name='player_achievements',
    )
    award_type = models.CharField(max_length=32, choices=AWARD_TYPE_CHOICES)
    historical_team = models.ForeignKey(
        'teams.Team',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='earned_tournament_achievements',
    )
    historical_team_name = models.CharField(max_length=100, blank=True)
    display_symbol = models.CharField(max_length=4)
    display_title = models.CharField(max_length=160)
    details = models.JSONField(default=dict, blank=True)
    awarded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['player', 'tournament', 'award_type'],
                name='unique_player_tournament_achievement',
            )
        ]
        ordering = ['-awarded_at', 'award_type']
        verbose_name = 'Player tournament achievement'
        verbose_name_plural = 'Player tournament achievements'

    def __str__(self):
        return f'{self.player.name} — {self.get_award_type_display()} ({self.tournament.name})'


# --- Mêlée Player Model ---
class MeleePlayer(models.Model):
    """Model for individual player registration in Mêlée tournaments"""
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name='melee_players')
    player = models.ForeignKey('teams.Player', on_delete=models.CASCADE)
    registered_at = models.DateTimeField(auto_now_add=True)
    assigned_team = models.ForeignKey('teams.Team', on_delete=models.SET_NULL, null=True, blank=True, 
                                     related_name='assigned_melee_players',
                                     help_text="Auto-generated team this player was assigned to")
    original_team = models.ForeignKey('teams.Team', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='original_melee_players',
                                     help_text="Original team before mêlée assignment for restoration")
    
    class Meta:
        unique_together = ('tournament', 'player')
        verbose_name = "Mêlée Player"
        verbose_name_plural = "Mêlée Players"
    
    def __str__(self):
        return f"{self.player.name} in {self.tournament.name}"


class MeleeRoundAssignment(models.Model):
    """One Player's explicit Mêlée state for one concrete tournament Round.

    This is deliberately scoped to Mêlée. It represents a competition roster,
    not Team membership. P4 generation and shuffle write it without changing
    Player.team; readers resolve this exact Round after MatchPlayer snapshots.
    """

    ASSIGNED = 'assigned'
    BYE = 'bye'
    WAITLISTED = 'waitlisted'
    WITHDRAWN = 'withdrawn'

    STATE_CHOICES = [
        (ASSIGNED, 'Assigned to team'),
        (BYE, 'Bye'),
        (WAITLISTED, 'Waitlisted'),
        (WITHDRAWN, 'Withdrawn'),
    ]

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name='melee_round_assignments',
    )
    round = models.ForeignKey(
        'Round',
        on_delete=models.CASCADE,
        related_name='melee_assignments',
        help_text='Concrete tournament round for this assignment state.',
    )
    player = models.ForeignKey(
        'teams.Player',
        on_delete=models.CASCADE,
        related_name='melee_round_assignments',
    )
    team = models.ForeignKey(
        'teams.Team',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='melee_round_assignments',
        help_text='Existing temporary tournament team when state is assigned.',
    )
    state = models.CharField(max_length=20, choices=STATE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('tournament', 'round', 'player'),
                name='unique_melee_round_assignment_player',
            ),
            models.CheckConstraint(
                condition=(
                    Q(state='assigned', team__isnull=False)
                    | Q(
                        state__in=('bye', 'waitlisted', 'withdrawn'),
                        team__isnull=True,
                    )
                ),
                name='melee_round_assignment_state_team',
            ),
        ]
        indexes = [
            models.Index(
                fields=('tournament', 'round', 'team', 'state'),
                name='melee_round_team_state_idx',
            ),
        ]
        ordering = ('round_id', 'state', 'team_id', 'player_id')
        verbose_name = 'Mêlée round assignment'
        verbose_name_plural = 'Mêlée round assignments'

    def clean(self):
        """Reject cross-tournament, non-Mêlée, and non-temp-Team assignments."""
        super().clean()
        errors = {}

        if self.tournament_id and not self.tournament.is_melee:
            errors['tournament'] = 'Round assignments are only valid for Mêlée tournaments.'

        if self.tournament_id and self.round_id and self.round.tournament_id != self.tournament_id:
            errors['round'] = 'The selected round belongs to a different tournament.'

        if self.tournament_id and self.player_id and not MeleePlayer.objects.filter(
            tournament_id=self.tournament_id,
            player_id=self.player_id,
        ).exists():
            errors['player'] = 'The player is not registered for this Mêlée tournament.'

        if self.state == self.ASSIGNED:
            if not self.team_id:
                errors['team'] = 'An assigned state requires a temporary tournament team.'
            elif not self.team.is_tournament_temp:
                errors['team'] = 'Assigned Mêlée teams must be temporary tournament teams.'
            elif self.tournament_id and not TournamentTeam.objects.filter(
                tournament_id=self.tournament_id,
                team_id=self.team_id,
            ).exists():
                errors['team'] = 'The temporary team is not enrolled in this tournament.'
        elif self.team_id:
            errors['team'] = 'Only an assigned state may reference a temporary team.'

        if errors:
            from django.core.exceptions import ValidationError
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # The database constraints handle concurrent conflicts.  Model
        # validation additionally protects normal ORM/admin writes from a
        # cross-tournament round or Team relationship that SQL cannot express.
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        team_name = self.team.name if self.team_id else self.get_state_display()
        return f'{self.player.name} — {team_name} ({self.round})'


class MeleeRoundTeamBye(models.Model):
    """The one temporary Team that receives a Super Mêlée Round BYE.

    ``TournamentTeam.received_bye_in_round`` is the established generic Swiss
    compatibility field, but it is mutable and temporary Team compositions
    change between Super Mêlée Rounds. This immutable round-scoped record
    preserves the actual Team BYE selection so Snake Draft can reconstruct
    individual player BYE history from the historical round assignments.
    """

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name='melee_round_team_byes',
    )
    round = models.ForeignKey(
        'Round',
        on_delete=models.CASCADE,
        related_name='melee_team_bye',
    )
    team = models.ForeignKey(
        Team,
        on_delete=models.CASCADE,
        related_name='melee_round_team_byes',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('tournament', 'round'),
                name='unique_melee_round_team_bye',
            ),
        ]
        indexes = [
            models.Index(
                fields=('tournament', 'round', 'team'),
                name='melee_round_bye_team_idx',
            ),
        ]
        ordering = ('round_id', 'team_id')
        verbose_name = 'Mêlée round team BYE'
        verbose_name_plural = 'Mêlée round team BYEs'

    def clean(self):
        """Require an enrolled temporary Team in this exact tournament Round."""
        super().clean()
        errors = {}
        if self.tournament_id and self.round_id and self.round.tournament_id != self.tournament_id:
            errors['round'] = 'The selected Round belongs to a different tournament.'
        if self.team_id:
            if not self.team.is_tournament_temp:
                errors['team'] = 'A Mêlée Round BYE requires a temporary tournament Team.'
            elif self.tournament_id and not TournamentTeam.objects.filter(
                tournament_id=self.tournament_id,
                team_id=self.team_id,
            ).exists():
                errors['team'] = 'The selected temporary Team is not enrolled in this tournament.'
        if errors:
            from django.core.exceptions import ValidationError
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.team.name} — BYE ({self.round})'


# --- Tournament Team Model ---
SYSTEM_FRIENDLY_GAMES_TEAM_NAME = "Friendly Games"
SYSTEM_FRIENDLY_GAMES_TEAM_PIN = "000000"
SYSTEM_TEAM_TOURNAMENT_MESSAGE = "System teams cannot be registered in tournaments."


def is_system_tournament_team(team):
    """Return True only for PFC's dedicated Friendly Games system team."""
    return bool(
        team
        and team.name == SYSTEM_FRIENDLY_GAMES_TEAM_NAME
        and team.pin == SYSTEM_FRIENDLY_GAMES_TEAM_PIN
    )


class TournamentTeam(models.Model):
    """Intermediate model for teams participating in a tournament with specific attributes."""
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE)
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    is_active = models.BooleanField(default=True, help_text="Whether the team is currently active in the tournament")
    seeding_position = models.PositiveIntegerField(null=True, blank=True)
    current_stage_number = models.PositiveIntegerField(default=1, help_text="The stage number the team is currently in (for multi-stage)")
    # Swiss System specific fields
    swiss_points = models.IntegerField(default=0, help_text="Points accumulated in Swiss format")
    buchholz_score = models.FloatField(default=0.0, help_text="Sum of opponents scores (Buchholz tie-breaker)")
    opponents_played = models.ManyToManyField(Team, related_name="played_against_in_tournament", blank=True)
    received_bye_in_round = models.PositiveIntegerField(null=True, blank=True, help_text="Round number in which the team received a bye")
    # VS Mode specific fields
    vs_points = models.IntegerField(default=0, help_text="Total VS Mode points accumulated across all VS encounters")
    # Add other format-specific fields as needed (e.g., group_id for poules)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("tournament", "team")
        ordering = ["-swiss_points", "-buchholz_score", "seeding_position", "id"] # Default ordering for Swiss

    def save(self, *args, **kwargs):
        # Final safeguard for every path that attempts to persist a tournament team,
        # including any direct create outside the normal registration forms.
        if self.team_id and is_system_tournament_team(self.team):
            from django.core.exceptions import ValidationError
            raise ValidationError(SYSTEM_TEAM_TOURNAMENT_MESSAGE)
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.team.name} in {self.tournament.name}"

    def update_swiss_stats(self):
        """Recalculates Swiss points and Buchholz score based on completed matches."""
        from matches.models import Match # Import locally
        
        points = 0
        opp_scores_sum = 0
        opponents = self.opponents_played.all()

        # Points from matches
        matches_as_team1 = Match.objects.filter(tournament=self.tournament, team1=self.team, status="completed")
        matches_as_team2 = Match.objects.filter(tournament=self.tournament, team2=self.team, status="completed")
        
        for match in matches_as_team1:
            if match.winner == self.team:
                points += 3
            # No draws in petanque - if not winner, then 0 points
            # Add opponent's score for Buchholz
            if match.team2:
                 opponent_tt = TournamentTeam.objects.filter(tournament=self.tournament, team=match.team2).first()
                 if opponent_tt: opp_scores_sum += opponent_tt.swiss_points

        for match in matches_as_team2:
            if match.winner == self.team:
                points += 3
            # No draws in petanque - if not winner, then 0 points
            # Add opponent's score for Buchholz
            if match.team1:
                 opponent_tt = TournamentTeam.objects.filter(tournament=self.tournament, team=match.team1).first()
                 if opponent_tt: opp_scores_sum += opponent_tt.swiss_points

        # Points from byes
        if self.received_bye_in_round is not None:
            points += 3 # Add points for the bye received
            # How to handle Buchholz for a bye? Often counts as playing against oneself or a fixed value.
            # Simple approach: Add own score to Buchholz sum if bye received.
            # opp_scores_sum += points # Or maybe self.swiss_points before recalculation?
            # Let's refine Buchholz later if needed.

        self.swiss_points = points
        # Buchholz needs careful calculation - requires opponent scores *after* they are updated.
        # It's better calculated globally after all points are updated for the round.
        # self.buchholz_score = opp_scores_sum # Temporarily store sum, recalculate globally later.
        self.save()

    # We might need a separate task/function to calculate Buchholz globally after all points are updated.

class TournamentRegistrationVoucher(models.Model):
    """A tournament-specific code required only for participant registration."""

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name="registration_vouchers",
    )
    code = models.CharField(max_length=40)
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    usage_limit = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Optional maximum successful registrations this voucher may authorize.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tournament", "code"],
                name="unique_tournament_registration_voucher_code",
            )
        ]
        ordering = ["tournament", "code"]

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        return super().save(*args, **kwargs)

    def is_currently_valid(self, now=None):
        """Return whether this voucher may authorize another successful registration."""
        now = now or timezone.now()
        if not self.is_active:
            return False
        if self.expires_at and self.expires_at <= now:
            return False
        if self.usage_limit is not None and self.redemptions.count() >= self.usage_limit:
            return False
        return True

    def __str__(self):
        return f"{self.tournament.name}: {self.code}"


class TournamentRegistrationVoucherRedemption(models.Model):
    """Audit record created only after a voucher-authorized registration succeeds."""

    voucher = models.ForeignKey(
        TournamentRegistrationVoucher,
        on_delete=models.CASCADE,
        related_name="redemptions",
    )
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL)
    player = models.ForeignKey("teams.Player", null=True, blank=True, on_delete=models.SET_NULL)
    redeemed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(Q(team__isnull=False, player__isnull=True) | Q(team__isnull=True, player__isnull=False)),
                name="registration_voucher_redemption_has_one_subject",
            ),
            models.UniqueConstraint(
                fields=["voucher", "team"],
                condition=Q(team__isnull=False),
                name="unique_registration_voucher_team_redemption",
            ),
            models.UniqueConstraint(
                fields=["voucher", "player"],
                condition=Q(player__isnull=False),
                name="unique_registration_voucher_player_redemption",
            ),
        ]
        ordering = ["-redeemed_at"]

    def __str__(self):
        subject = self.team or self.player
        return f"{self.voucher.code} → {subject}"


# --- Tournament Court Model --- 
class TournamentCourt(models.Model):
    """Intermediate model for assigning specific courts to a tournament."""
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE)
    court = models.ForeignKey(Court, on_delete=models.CASCADE)
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("tournament", "court")

    def __str__(self):
        return f"Court {self.court.number} for {self.tournament.name}"


# --- Multi-Stage Models (Simplified - No Round model shown previously) ---
class Stage(models.Model):
    """Model for individual stages within a multi-stage tournament"""
    STAGE_FORMATS = [
        ("swiss", "Swiss System"),
        ("smart_swiss", "Smart Swiss System"),
        ("wtf", "WTF (πετΑ Index)"),
        ("poule", "Poules/Groups"),
        ("knockout", "Knockout"),
        ("round_robin", "Round Robin"),
    ]
    
    tournament = models.ForeignKey(Tournament, related_name="stages", on_delete=models.CASCADE)
    stage_number = models.PositiveIntegerField()
    name = models.CharField(max_length=100, blank=True)
    format = models.CharField(max_length=20, choices=STAGE_FORMATS)
    num_qualifiers = models.PositiveIntegerField(help_text="Number of teams advancing FROM this stage (0 for final stage)")
    num_rounds_in_stage = models.PositiveIntegerField(default=1, help_text="Number of rounds within this stage (e.g., for Swiss)")
    
    # New field for Incomplete Round Robin
    num_matches_per_team = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Number of matches per team for Incomplete Round Robin format (leave blank for full Round Robin)"
    )
    
    third_place_playoff = models.BooleanField(
        default=False,
        help_text="Optional bronze Match after Knockout semifinals; off means shared third place.",
    )

    # settings = models.JSONField(null=True, blank=True) # For group size, etc.
    is_complete = models.BooleanField(default=False)
    progression_message = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Read-only organizer status from the most recent stage progression attempt.",
    )
    
    class Meta:
        unique_together = ("tournament", "stage_number")
        ordering = ["stage_number"]
    
    def check_and_update_completion(self):
        """Check if all matches in this stage are completed and update is_complete status"""
        from matches.models import Match
        
        # Get all matches for this stage
        stage_matches = Match.objects.filter(round__stage=self)
        total_matches = stage_matches.count()
        
        if total_matches == 0:
            # No matches in this stage yet
            return False
            
        completed_matches = stage_matches.filter(status='completed').count()
        
        # Update completion status
        was_complete = self.is_complete
        self.is_complete = (completed_matches == total_matches)
        
        if self.is_complete != was_complete:
            self.save()
            logger.info(f"Updated {self} completion status: {self.is_complete} ({completed_matches}/{total_matches} matches completed)")
        
        return self.is_complete
        
    def __str__(self):
        return f"Stage {self.stage_number}: {self.name or self.get_format_display()} ({self.tournament.name})"

    def save(self, *args, **kwargs):
        if not self.name:
            self.name = f"Stage {self.stage_number} - {self.get_format_display()}"
        super().save(*args, **kwargs)

    def generate_stage_matches(self):
        """Generate matches for this specific stage based on its format."""
        from matches.models import Match
        import random
        import math
        
        logger.info(f"Generating matches for {self}")
        
        # Get active teams for this stage
        teams_qs = self.tournament.tournamentteam_set.filter(
            is_active=True, 
            current_stage_number=self.stage_number
        ).select_related("team")
        teams = list(teams_qs)
        
        if len(teams) < 2:
            logger.warning(f" Not enough active teams ({len(teams)}) for stage {self.stage_number}")
            return 0
            
        logger.info(f"Found {len(teams)} teams for stage {self.stage_number}")

        # Round Robin has one persisted Round per real playing round.  It never
        # uses Court count to limit its Match count or pre-creates later Rounds.
        if self.format == "round_robin":
            from .round_robin import (
                RoundRobinConfigurationError,
                materialize_round_robin_round,
            )

            try:
                materialized = materialize_round_robin_round(
                    tournament=self.tournament,
                    stage=self,
                    teams=teams,
                    round_number=1,
                )
            except RoundRobinConfigurationError as exc:
                logger.error("Cannot generate Round Robin Stage %s: %s", self.id, exc)
                return 0

            if not materialized.created_matches:
                return 0
            from tournaments.lineup_lifecycle import open_round_lineup_window
            from tournaments.lineup_clock import wake_lineup_clock

            open_round_lineup_window(materialized.round.id)
            transaction.on_commit(wake_lineup_clock)
            if not self.tournament.current_round_number:
                self.tournament.current_round_number = materialized.round.number
                self.tournament.save(update_fields=["current_round_number"])
            return materialized.match_count
        
        # Check if tournament has courts
        if not self.tournament.courts.exists():
            logger.error(f" No courts assigned to tournament {self.tournament.name}")
            return 0
            
        # Get or create the round for this stage
        round_obj, created = Round.objects.get_or_create(
            tournament=self.tournament,
            stage=self,
            number_in_stage=1,
            defaults={
                'number': self._get_next_round_number(),
                'name': f"Round 1"
            }
        )
        
        if created:
            logger.info(f"Created round: {round_obj}")
        else:
            logger.info(f"Using existing round: {round_obj}")
            # Clear only pending/scheduled matches for this round if regenerating - preserve completed matches
            Match.objects.filter(
                tournament=self.tournament, 
                round=round_obj,
                status__in=['pending', 'scheduled']
            ).delete()
        
        # Generate matches based on stage format and return match count
        matches_created = 0
        if self.format == "swiss":
            matches_created = self._generate_swiss_matches(teams, round_obj)
        elif self.format == "smart_swiss":
            matches_created = self._generate_smart_swiss_matches(teams, round_obj)
        elif self.format == "wtf":
            matches_created = self._generate_wtf_matches(teams, round_obj)
        elif self.format == "knockout":
            matches_created = self._generate_knockout_matches(teams, round_obj)
        elif self.format == "poule":
            matches_created = self._generate_poule_matches(teams, round_obj)
        else:
            logger.error(f" Unknown stage format '{self.format}'")
            return 0
            
        logger.info(f"Created {matches_created} matches for {self}")

        if matches_created > 0:
            # Match creation only opens the persisted server-side lineup window.
            # It never reserves a Court or depends on a phone Start request.
            from tournaments.lineup_lifecycle import open_round_lineup_window
            from tournaments.lineup_clock import wake_lineup_clock

            open_round_lineup_window(round_obj.id)
            transaction.on_commit(wake_lineup_clock)
        
        # Update tournament current_round_number if this is the first round
        if matches_created > 0 and not self.tournament.current_round_number:
            self.tournament.current_round_number = 1
            self.tournament.save()
            logger.info(f"Set current_round_number to 1 for {self.tournament.name}")
        
        return matches_created
            
    def _get_next_round_number(self):
        """Get the next available round number for the tournament."""
        last_round = self.tournament.rounds.order_by('-number').first()
        return (last_round.number + 1) if last_round else 1
        
    def _generate_round_robin_matches(self, teams, round_obj):
        """Compatibility entry point for one shared logical RR Round only."""

        from .round_robin import materialize_round_robin_round

        materialized = materialize_round_robin_round(
            tournament=self.tournament,
            stage=self,
            teams=teams,
            round_number=round_obj.number_in_stage,
        )
        return materialized.match_count if materialized.created_matches else 0
    
    def _generate_partial_round_robin_matches(self, teams, round_obj):
        """Compatibility entry point for the shared partial RR scheduler."""

        from .round_robin import materialize_round_robin_round

        materialized = materialize_round_robin_round(
            tournament=self.tournament,
            stage=self,
            teams=teams,
            round_number=round_obj.number_in_stage,
        )
        return materialized.match_count if materialized.created_matches else 0

    def _generate_swiss_matches(self, teams, round_obj):
        """Generate Swiss system matches for the first round."""
        from matches.models import Match
        
        logger.info(f"Generating Swiss matches for {len(teams)} teams")
        
        # For first round, pair teams randomly or by seeding
        teams_copy = teams.copy()
        random.shuffle(teams_copy)  # Random pairing for first round
        
        matches_created = 0
        for i in range(0, len(teams_copy) - 1, 2):
            match = Match.objects.create(
                tournament=self.tournament,
                round=round_obj,
                team1=teams_copy[i].team,
                team2=teams_copy[i + 1].team,
                status="pending",
                time_limit_minutes=self.tournament.default_time_limit_minutes
            )
            matches_created += 1
            logger.debug(f"Created match: {teams_copy[i].team} vs {teams_copy[i + 1].team}")
            
        # Handle odd number of teams (bye)
        if len(teams_copy) % 2 == 1:
            bye_team = teams_copy[-1]
            bye_team.received_bye_in_round = round_obj.number_in_stage
            bye_team.save()
            logger.debug(f"{bye_team.team} receives a bye")
            
        logger.info(f"Created {matches_created} Swiss matches")
        return matches_created
        
    def _generate_smart_swiss_matches(self, teams, round_obj):
        """Generate Smart Swiss system matches for the first round."""
        from matches.models import Match
        from .swiss_algorithms import generate_smart_swiss_round
        
        logger.info(f"Generating Smart Swiss matches for {len(teams)} teams")
        
        # For first round of Smart Swiss, we can use random pairing like regular Swiss
        # The Smart Swiss algorithm is used for subsequent rounds
        teams_copy = teams.copy()
        random.shuffle(teams_copy)  # Random pairing for first round
        
        matches_created = 0
        for i in range(0, len(teams_copy) - 1, 2):
            match = Match.objects.create(
                tournament=self.tournament,
                round=round_obj,
                stage=self,  # Important: set the stage for multi-stage tournaments
                team1=teams_copy[i].team,
                team2=teams_copy[i + 1].team,
                status="pending",
                time_limit_minutes=self.tournament.default_time_limit_minutes
            )
            matches_created += 1
            logger.debug(f"Created Smart Swiss match: {teams_copy[i].team} vs {teams_copy[i + 1].team}")
            
        # Handle odd number of teams (bye)
        if len(teams_copy) % 2 == 1:
            bye_team = teams_copy[-1]
            bye_team.received_bye_in_round = round_obj.number_in_stage
            bye_team.save()
            logger.debug(f"{bye_team.team} receives a bye in Smart Swiss")
            
        logger.info(f"Created {matches_created} Smart Swiss matches")
        return matches_created
        
    def _generate_wtf_matches(self, teams, round_obj):
        """Generate WTF (πετΑ Index) system matches for the first round."""
        from matches.models import Match
        import random
        
        logger.info(f"Generating WTF matches for {len(teams)} teams")
        
        # For first round of WTF, we use random pairing like Swiss
        # The WTF πετΑ Index algorithm is used for subsequent rounds
        teams_copy = teams.copy()
        random.shuffle(teams_copy)  # Random pairing for first round
        
        matches_created = 0
        for i in range(0, len(teams_copy) - 1, 2):
            match = Match.objects.create(
                tournament=self.tournament,
                round=round_obj,
                stage=self,  # Important: set the stage for multi-stage tournaments
                team1=teams_copy[i].team,
                team2=teams_copy[i + 1].team,
                status="pending",
                time_limit_minutes=self.tournament.default_time_limit_minutes
            )
            matches_created += 1
            logger.debug(f"Created WTF match: {teams_copy[i].team} vs {teams_copy[i + 1].team}")
            
        # Handle odd number of teams (bye)
        if len(teams_copy) % 2 == 1:
            bye_team = teams_copy[-1]
            # Note: bye handling for multi-stage tournaments may need special logic
            logger.info(f"{bye_team.team} receives a bye in WTF round 1")
        
        logger.info(f"Created {matches_created} WTF matches")
        return matches_created
        
    def _generate_knockout_matches(self, teams, round_obj):
        """Generate knockout matches with proper bracket structure."""
        from matches.models import Match
        
        logger.info(f"Generating knockout matches for {len(teams)} teams")
        
        # Shuffle teams for random bracket
        teams_copy = teams.copy()
        random.shuffle(teams_copy)
        
        matches_created = 0
        # Pair teams for first round
        for i in range(0, len(teams_copy) - 1, 2):
            match = Match.objects.create(
                tournament=self.tournament,
                round=round_obj,
                team1=teams_copy[i].team,
                team2=teams_copy[i + 1].team,
                status="pending",
                time_limit_minutes=self.tournament.default_time_limit_minutes
            )
            matches_created += 1
            logger.debug(f"Created match: {teams_copy[i].team} vs {teams_copy[i + 1].team}")
            
        # Handle odd number of teams (bye to next round)
        if len(teams_copy) % 2 == 1:
            bye_team = teams_copy[-1]
            logger.debug(f"{bye_team.team} advances with a bye")
            
        logger.info(f"Created {matches_created} knockout matches")
        return matches_created
        
    def _generate_poule_matches(self, teams, round_obj):
        """Generate poule/group matches."""
        # For now, treat as round-robin within groups
        # This can be enhanced later to create actual groups
        return self._generate_round_robin_matches(teams, round_obj)

class Round(models.Model):
    """Model for tournament rounds"""
    tournament = models.ForeignKey(Tournament, related_name="rounds", on_delete=models.CASCADE)
    stage = models.ForeignKey(Stage, related_name="rounds", on_delete=models.CASCADE, null=True, blank=True)
    number = models.PositiveIntegerField(help_text="Overall round number in the tournament")
    number_in_stage = models.PositiveIntegerField(default=1, help_text="Round number within the current stage")
    name = models.CharField(max_length=100, blank=True)
    is_complete = models.BooleanField(default=False)
    lineup_deadline_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Authoritative server deadline for this Round's lineup window.",
    )
    lineups_frozen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the server froze the Round's final match lineups.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        unique_together = ("tournament", "stage", "number_in_stage")
        constraints = [
            # ``number`` is the documented overall Round identity and must be
            # stable across stage transitions and concurrent automation calls.
            models.UniqueConstraint(
                fields=("tournament", "number"),
                name="unique_tournament_overall_round",
            ),
        ]
        indexes = [
            models.Index(
                fields=("lineups_frozen_at", "lineup_deadline_at"),
                name="round_lineup_dead_idx",
            ),
            models.Index(
                fields=("tournament", "is_complete", "number"),
                name="round_tourn_complete_idx",
            ),
        ]
        ordering = ["number"]
        
    def __str__(self):
        stage_info = f" (Stage {self.stage.stage_number})" if self.stage else ""
        return f"Round {self.number}{stage_info} - {self.tournament.name}"
        
    def save(self, *args, **kwargs):
        if not self.name:
            self.name = f"Round {self.number}"
        super().save(*args, **kwargs)


class RoundLifecycleTransition(models.Model):
    """Durable, exactly-once work owned by a completed Tournament Round.

    A Match completion only claims this record after the final unresolved Match
    has finished.  Expensive standings, Super Mêlée preparation, successor
    generation, and leaderboard publication are consequently one Round-scoped
    operation rather than a Tournament-wide action for every Match.
    """

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (PROCESSING, "Processing"),
        (COMPLETED, "Completed"),
        (FAILED, "Failed"),
    ]

    round = models.OneToOneField(
        Round,
        related_name="lifecycle_transition",
        on_delete=models.CASCADE,
    )
    tournament = models.ForeignKey(
        Tournament,
        related_name="round_lifecycle_transitions",
        on_delete=models.CASCADE,
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=PENDING)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("tournament", "status", "created_at"),
                name="round_transition_status_idx",
            ),
        ]

    def clean(self):
        if self.round_id and self.tournament_id and self.round.tournament_id != self.tournament_id:
            from django.core.exceptions import ValidationError
            raise ValidationError({"round": "Round belongs to a different tournament."})

    def __str__(self):
        return f"Round transition {self.round_id}: {self.status}"

class Bracket(models.Model):
    """Model for knockout tournament brackets"""
    tournament = models.ForeignKey(Tournament, related_name="brackets", on_delete=models.CASCADE)
    stage = models.ForeignKey(Stage, related_name="brackets", on_delete=models.CASCADE, null=True, blank=True)
    round = models.ForeignKey(Round, related_name="brackets", on_delete=models.CASCADE)
    position = models.PositiveIntegerField(help_text="Position in the bracket (e.g., 1, 2, 3...)")
    name = models.CharField(max_length=100, blank=True)
    parent_bracket = models.ForeignKey("self", related_name="child_brackets", on_delete=models.SET_NULL, null=True, blank=True)
    
    class Meta:
        unique_together = ("tournament", "round", "position")
        ordering = ["round", "position"]
        
    def __str__(self):
        return f"Bracket {self.position} - Round {self.round.number} ({self.tournament.name})"


# Import partnership tracking models and mêlée player stats
from .partnership_models import MeleePartnership, MeleeShuffleHistory, MeleePlayerStats

# Import poule/group models
from .poule_models import Poule, PouleTeam


# ---------------------------------------------------------------------------
# VS Mode models
# ---------------------------------------------------------------------------

class VSEncounter(models.Model):
    """
    Represents a single Team-vs-Team encounter in VS Mode.

    One VSEncounter groups all sub-games (Tête-à-tête, Doubles, Triples)
    played between two teams.  Points are accumulated from sub-game results
    and stored here for fast leaderboard queries.
    """
    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name='vs_encounters',
    )
    team1 = models.ForeignKey(
        Team,
        on_delete=models.CASCADE,
        related_name='vs_encounters_as_team1',
    )
    team2 = models.ForeignKey(
        Team,
        on_delete=models.CASCADE,
        related_name='vs_encounters_as_team2',
    )
    team1_points = models.IntegerField(default=0, help_text="VS points scored by team1 in this encounter")
    team2_points = models.IntegerField(default=0, help_text="VS points scored by team2 in this encounter")
    sheet_referee_required = models.BooleanField(default=False)
    sheet_digest = models.CharField(max_length=64, blank=True, default="")
    sheet_issued_at = models.DateTimeField(null=True, blank=True)
    # Immutable frozen PDF bytes live in Postgres; not an ephemeral Render filesystem.
    sheet_pdf = models.BinaryField(null=True, blank=True, editable=False)
    is_complete = models.BooleanField(
        default=False,
        help_text="True when all sub-games in this encounter have been completed",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return (
            f"VS: {self.team1.name} vs {self.team2.name} "
            f"({self.team1_points}–{self.team2_points}) [{self.tournament.name}]"
        )


class VSSheetAttestation(models.Model):
    """QR-confirmed acknowledgement of one completed VS encounter's match sheet.

    Roles are explicitly scoped to an encounter, not a global tournament.
    Retain printable identity snapshots and a digest of the approved contents;
    subsequent data edits invalidate the displayed acknowledgement.
    This is an accountable QR action, not a qualified digital signature.
    """
    ROLE_TEAM1 = "team1"
    ROLE_TEAM2 = "team2"
    ROLE_REFEREE = "referee"
    ROLE_CHOICES = [
        (ROLE_TEAM1, "Team 1 representative"),
        (ROLE_TEAM2, "Team 2 representative"),
        (ROLE_REFEREE, "Voluntary referee (not certified)"),
    ]

    encounter = models.ForeignKey(
        "tournaments.VSEncounter", on_delete=models.CASCADE,
        related_name="sheet_attestations",
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    player = models.ForeignKey(
        "teams.Player", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="vs_sheet_attestations",
    )
    player_name = models.CharField(max_length=100)
    team_name = models.CharField(max_length=100, blank=True)
    remarks = models.TextField(blank=True, default="Όλα καλώς")
    sheet_digest = models.CharField(max_length=64)
    attested_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("encounter", "role"),
                name="unique_vs_sheet_attestation_role",
            ),
        ]

    def __str__(self):
        return f"{self.encounter_id}: {self.role} by {self.player_name}"


class VSLineup(models.Model):
    """
    Records the player lineup submitted by one team for a single VS sub-game.

    Security rule: opponent lineup MUST NOT be exposed until BOTH lineups are
    locked.  This is enforced server-side in the view layer — never by CSS.
    """
    match = models.ForeignKey(
        'matches.Match',
        on_delete=models.CASCADE,
        related_name='vs_lineups',
    )
    team = models.ForeignKey(
        Team,
        on_delete=models.CASCADE,
        related_name='vs_lineup_entries',
    )
    players = models.ManyToManyField(
        'teams.Player',
        related_name='vs_lineup_participations',
        blank=True,
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    is_locked = models.BooleanField(
        default=True,
        help_text="Once locked, the lineup is final and cannot be changed",
    )

    class Meta:
        unique_together = ('match', 'team')

    def __str__(self):
        locked_str = "locked" if self.is_locked else "pending"
        return f"Lineup [{locked_str}]: {self.team.name} for match {self.match_id}"
