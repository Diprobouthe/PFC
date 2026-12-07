"""
Simple MELE Tournament Creator
Creates tournaments using existing admin infrastructure without model changes
"""
from django.shortcuts import render, redirect
from django.urls import reverse
from django.contrib import messages
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_protect
from django.utils import timezone
from django.db import transaction
from datetime import datetime, timedelta
import logging
import random
import string

from tournaments.models import Tournament, Stage
from teams.models import Team, Player
from courts.models import CourtComplex, Court


logger = logging.getLogger(__name__)

# Import Simple Creator models for dynamic scenario loading
try:
    from simple_creator.models import TournamentScenario, VoucherCode
    USE_DYNAMIC_SCENARIOS = True
except ImportError:
    USE_DYNAMIC_SCENARIOS = False

# Fallback hardcoded scenarios (if models not available)
FALLBACK_SCENARIOS = {
    'fair': {
        'name': 'Fair',
        'description': 'Balanced tournament with Swiss rounds',
        'is_free': True,
        'tournament_type': 'swiss',
        'draft_type': 'balance',
        'num_rounds': 3,
        'max_doubles': 12,
        'max_triples': 18,
    },
    'madness': {
        'name': 'Madness',
        'description': 'Exciting tournament with partial round robin',
        'is_free': False,
        'tournament_type': 'round_robin',
        'draft_type': 'snake',
        'matches_per_team': 3,
        'max_doubles': 12,
        'max_triples': 18,
    }
}


# TournamentScenario owns the user-facing Scenario vocabulary, while
# Tournament.generate_melee_teams() owns the canonical generator vocabulary.
# Keep their compatibility mapping at this live handoff so Scenario changes
# cannot silently select the generator's random fallback.
_SCENARIO_DRAFT_ALGORITHM_ALIASES = {
    'snake': 'snake_draft',
    'snake_draft': 'snake_draft',
    'balance': 'balanced',
    'balanced': 'balanced',
    'random': 'random',
}


def normalize_melee_draft_algorithm(draft_type):
    """Return a canonical Tournament.generate_melee_teams() algorithm token.

    Scenario records use ``snake`` and ``balance``. Direct administrative
    generation already uses the generator's canonical ``snake_draft`` and
    ``balanced`` values, which are retained as safe aliases here. An unknown
    Scenario value retains the generator's historic random fallback, but emits
    a warning so it cannot be mistaken for a configured Snake or Balance run.
    """
    token = str(draft_type or '').strip().lower()
    if not token:
        logger.warning(
            'Simple Creator Mêlée draft type is missing; using the legacy balanced default.'
        )
        return 'balanced'

    algorithm = _SCENARIO_DRAFT_ALGORITHM_ALIASES.get(token)
    if algorithm:
        return algorithm

    logger.warning(
        'Unknown Simple Creator Mêlée draft type %r; using the generator random fallback.',
        draft_type,
    )
    return 'random'


# Fallback hardcoded voucher codes (if models not available)
VOUCHER_CODES = {
    'MAD58RJU': {
        'used': False,
        'scenario': 'madness'
    },
    'MAD58RJJ': {
        'used': False,
        'scenario': 'madness'
    },
    'SWISS123': {
        'used': False,
        'scenario': 'swiss_plus_random'
    },
    'MADNESS1': {
        'used': False,
        'scenario': 'madness_for_more'
    }
}

def get_available_scenarios():
    """Get all available tournament scenarios from database or fallback"""
    if USE_DYNAMIC_SCENARIOS:
        try:
            scenarios = {}
            for scenario in TournamentScenario.objects.all():
                scenarios[scenario.name] = {
                    'id': scenario.id,
                    'name': scenario.get_localized_display_name(),
                    'description': scenario.get_localized_description(),
                    'image_url': scenario.image.url if scenario.image else '',
                    'is_free': scenario.is_free,
                    'scenario_mode': getattr(scenario, 'scenario_mode', 'melee'),
                    'tournament_type': scenario.tournament_type,
                    'draft_type': scenario.draft_type,
                    'num_rounds': scenario.num_rounds,
                    'matches_per_team': getattr(scenario, 'matches_per_team', 3),
                    'vs_default_num_matches': getattr(scenario, 'vs_default_num_matches', 11),
                    # Supported formats — drives which format cards are shown in the creator
                    'supports_singles': getattr(scenario, 'supports_singles', False),
                    'supports_doubles': getattr(scenario, 'supports_doubles', True),
                    'supports_triples': getattr(scenario, 'supports_triples', True),
                    'max_singles': scenario.max_singles_players,
                    'max_doubles': scenario.max_doubles_players,
                    'max_triples': scenario.max_triples_players,
                    # The Scenario is the sole court-cap source for the creator.
                    'max_courts': scenario.max_courts,
                    'recommended_courts': scenario.recommended_courts,
                    'pregame_countdown_minutes': getattr(scenario, 'pregame_countdown_minutes', None),
                    'lineup_selection_seconds': getattr(scenario, 'lineup_selection_seconds', 0),
                }
            return scenarios
        except Exception:
            pass
    
    # Fallback to hardcoded scenarios
    return FALLBACK_SCENARIOS


def simple_creator_home(request):
    """Simple tournament creator home page"""
    from community.prize_creator import context as prize_context
    return render(request, 'simple_creator.html', {
        'scenarios': get_available_scenarios(),
        **prize_context(request),
        # No longer need court_complexes for virtual courts
    })


def create_simple_tournament(request):
    """Keep the original free path; funded creation is an atomic opt-in."""
    if request.method != "POST" or (request.POST.get("prize_funding", "free") == "free"
            and request.POST.get("entry_fee", "0") in ("", "0", "0.0", "0.00", "0.000")):
        return _create_simple_tournament(request)
    from community.prize_creator import parse
    from community.services import EconomyError
    try:
        funding = parse(request)
        with transaction.atomic():
            response = _create_simple_tournament(request, funding=funding)
            if getattr(response, "url", None) != reverse("simple_creator_success"):
                transaction.set_rollback(True)
            return response
    except EconomyError as exc:
        messages.error(request, str(exc))
        return redirect("simple_creator_home")


def _create_simple_tournament(request, funding=None):
    """Create a simple tournament using virtual courts"""
    if request.method != 'POST':
        return redirect('simple_creator_home')
    
    try:
        # Get form data
        scenario_key = request.POST.get('scenario')
        format_type = request.POST.get('format')
        num_courts = int(request.POST.get('num_courts', 3))
        voucher_code = request.POST.get('voucher_code', '').strip()
        
        # Validate inputs
        # For VS mode, format_type is not required (the full structure is always created)
        scenario_data_check = get_available_scenarios().get(scenario_key, {})
        is_vs_scenario = scenario_data_check.get('scenario_mode') == 'vs_mode'
        num_vs_matches = int(scenario_data_check.get('vs_default_num_matches', 11) or 11)
        if is_vs_scenario:
            # VS is an Independent Games encounter. The administrator chooses
            # only the number of open-format matches the two teams will play.
            try:
                num_vs_matches = int(request.POST.get('num_vs_matches', num_vs_matches))
            except (TypeError, ValueError):
                messages.error(request, 'Number of VS matches must be a whole number.')
                return redirect('simple_creator_home')
            if num_vs_matches < 1:
                messages.error(request, 'A VS tournament must contain at least one match.')
                return redirect('simple_creator_home')
            format_type = 'vs'  # explicit non-generic VS creation sentinel
        if not all([scenario_key, num_courts]) or (not is_vs_scenario and not format_type):
            messages.error(request, 'Please fill all required fields')
            return redirect('simple_creator_home')
        
        scenarios = get_available_scenarios()
        scenario = scenarios.get(scenario_key)
        if not scenario:
            messages.error(request, 'Invalid scenario selected')
            return redirect('simple_creator_home')

        # The configured Scenario court limit is authoritative in every
        # creator path.  Do not rely on browser options for this check.
        scenario_obj = None
        if USE_DYNAMIC_SCENARIOS:
            try:
                scenario_obj = TournamentScenario.objects.get(id=scenario['id'])
            except TournamentScenario.DoesNotExist:
                messages.error(request, 'Scenario configuration is no longer available.')
                return redirect('simple_creator_home')
            if num_courts < 1 or num_courts > scenario_obj.max_courts:
                messages.error(
                    request,
                    f'This Scenario allows between 1 and {scenario_obj.max_courts} courts.'
                )
                return redirect('simple_creator_home')
        
        # Validate voucher for paid scenarios
        if not scenario['is_free']:
            if USE_DYNAMIC_SCENARIOS:
                # Use VoucherCode model
                try:
                    print(f"DEBUG: Looking for voucher code: {voucher_code}")
                    print(f"DEBUG: Scenario key: {scenario_key}")
                    voucher = VoucherCode.objects.get(code=voucher_code, is_used=False)
                    print(f"DEBUG: Found voucher: {voucher.code}, scenario: {voucher.scenario.name}")
                    if voucher.scenario.name != scenario_key:
                        print(f"DEBUG: Scenario mismatch: {voucher.scenario.name} != {scenario_key}")
                        messages.error(request, 'Voucher code is not valid for this scenario')
                        return redirect('simple_creator_home')
                except VoucherCode.DoesNotExist:
                    print(f"DEBUG: Voucher not found or already used")
                    messages.error(request, 'Invalid or already used voucher code')
                    return redirect('simple_creator_home')
            else:
                # Fallback to hardcoded vouchers
                if not voucher_code or voucher_code not in VOUCHER_CODES:
                    messages.error(request, 'Valid voucher code required for this scenario')
                    return redirect('simple_creator_home')
                
                voucher = VOUCHER_CODES[voucher_code]
                if voucher['used'] or voucher['scenario'] != scenario_key:
                    messages.error(request, 'Invalid or already used voucher code')
                    return redirect('simple_creator_home')
        
        # Resolve the Scenario's venue timezone, not the server timezone.
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        from django.utils.dateparse import parse_datetime

        if scenario_obj is None:
            messages.error(request, 'A configured Scenario is required to schedule a tournament.')
            return redirect('simple_creator_home')
        venue = scenario_obj.default_court_complex
        try:
            venue_tz = ZoneInfo(venue.timezone_name)
        except (ZoneInfoNotFoundError, TypeError, ValueError):
            messages.error(request, 'The selected Court Complex has an invalid timezone.')
            return redirect('simple_creator_home')

        created_at = timezone.now()
        schedule_mode = request.POST.get('schedule_mode', 'now')
        if schedule_mode == 'now':
            start_datetime = created_at + timedelta(minutes=30)
        elif schedule_mode == 'scheduled':
            local_start = parse_datetime(request.POST.get('scheduled_start', ''))
            if local_start is None or local_start.tzinfo is not None:
                messages.error(request, 'Choose a valid local start date and time.')
                return redirect('simple_creator_home')
            start_datetime = local_start.replace(tzinfo=venue_tz)
            # Reject nonexistent local wall times (DST spring-forward).
            if start_datetime.astimezone(ZoneInfo('UTC')).astimezone(venue_tz).replace(tzinfo=None) != local_start:
                messages.error(request, 'This local time does not exist at the selected venue.')
                return redirect('simple_creator_home')
            if start_datetime <= created_at:
                messages.error(request, 'Start must be in the future. Choose a later time or use Now.')
                return redirect('simple_creator_home')
        else:
            messages.error(request, 'Invalid tournament scheduling option.')
            return redirect('simple_creator_home')
        end_datetime = start_datetime + timedelta(hours=3)
        event_date = timezone.localtime(start_datetime, venue_tz).date()
        
        # Create tournament using virtual courts
        # 'singles' maps to max_singles; 'doubles' to max_doubles; 'triples' to max_triples
        max_players = scenario.get(f'max_{format_type}', 24)
        # A title must identify one Scenario-created Tournament unambiguously.
        # The counter is persisted per Scenario and printed event date; its
        # allocator serializes concurrent creates under the Scenario row lock.
        if scenario_obj is not None:
            from simple_creator.tournament_naming import allocate_scenario_tournament_title

            tournament_name = allocate_scenario_tournament_title(
                scenario=scenario_obj,
                event_date=event_date,
                display_name=scenario['name'],
            )
        else:
            # Only the inactive, code-only fallback lacks a persistent Scenario
            # identity. Keep its historical title behavior rather than creating
            # an unreliable name-derived counter.
            tournament_name = f"{scenario['name']} - {event_date.strftime('%Y-%m-%d')}"
        
        # Determine scenario mode (default to 'melee' for backwards compatibility)
        scenario_mode = scenario.get('scenario_mode', 'melee')
        is_melee_mode = scenario_mode in ('melee', 'super_melee')
        is_super_melee = scenario_mode == 'super_melee'
        is_team_mode = scenario_mode == 'team'
        is_vs_mode = scenario_mode == 'vs_mode'

        # Get timer and pregame countdown from scenario
        timer_minutes = scenario.get('pregame_countdown_minutes', None)  # match time limit
        pregame_countdown = None
        lineup_selection_seconds = int(scenario.get('lineup_selection_seconds', 0) or 0)
        scenario_certifying_entity = None
        if scenario_obj is not None:
            timer_minutes = scenario_obj.default_time_limit_minutes
            pregame_countdown = scenario_obj.pregame_countdown_minutes  # may be None
            lineup_selection_seconds = scenario_obj.lineup_selection_seconds
            scenario_certifying_entity = scenario_obj.certifying_entity

        # Build tournament kwargs based on mode.
        # Tournament.save() derives play_format from the boolean flags, so we must set the
        # correct flag for each format:
        #   singles  → has_tete_a_tete=True  (play_format='tete_a_tete')
        #   doubles  → has_doublets=True      (play_format='doublets')
        #   triples  → has_triplets=True      (play_format='triplets')
        _play_fmt_map = {
            'singles': 'tete_a_tete',
            'doubles': 'doublets',
            'triples': 'triplets',
            'vs': 'mixed',
        }
        _play_fmt = _play_fmt_map.get(format_type, 'doublets')
        tournament_kwargs = dict(
            name=tournament_name,
            description=(
                f"VS encounter: exactly two teams, {num_vs_matches} open-format matches, "
                f"and {num_courts} courts"
                if is_vs_mode else
                f"Simple {scenario['name']} tournament ({scenario_mode.replace('_', ' ').title()}) with {num_courts} courts"
            ),
            start_date=start_datetime,
            end_date=end_datetime,
            format="independent_games" if is_vs_mode else "multi_stage",
            play_format=_play_fmt,
            has_tete_a_tete=(format_type == 'singles'),
            has_doublets=(format_type == 'doubles'),
            has_triplets=(format_type == 'triples'),
            is_active=True,
            automation_status="idle",
            default_time_limit_minutes=timer_minutes,
            lineup_selection_seconds=lineup_selection_seconds,
            certifying_entity=scenario_certifying_entity,
        )
        if pregame_countdown is not None:
            tournament_kwargs['pregame_countdown_minutes'] = pregame_countdown

        if is_vs_mode:
            # VS Mode is an encounter between exactly two teams.  All pending
            # matches begin without a format; their equal-sized lineups decide
            # whether they become Tête-à-tête, Doublettes, or Triplettes.
            tournament_kwargs.update(
                is_melee=False,
                melee_teams_generated=False,
                max_participants=2,  # VS is always exactly two registered teams
                play_format='mixed',
                has_tete_a_tete=True,
                has_doublets=True,
                has_triplets=True,
                allowed_match_types={
                    'vs_mode': True,
                    'vs_num_matches': num_vs_matches,
                    'allowed_match_types': ['tete_a_tete', 'doublet', 'triplet'],
                    'allow_mixed': False,
                },
            )
        elif is_melee_mode:
            # Mêlée and Super Mêlée: individual player registration, dynamic team generation
            # singles → tete_a_tete (1-player temp teams); doubles → doublets; triples → triplets
            _melee_fmt = {
                'singles': 'tete_a_tete',
                'doubles': 'doublets',
                'triples': 'triplets',
            }.get(format_type, 'doublets')
            tournament_kwargs.update(
                is_melee=True,
                melee_format=_melee_fmt,
                melee_teams_generated=False,
                max_participants=max_players,
                shuffle_players_after_round=is_super_melee,
            )
        else:
            # Normal Team Tournament: team-based registration, no melee
            tournament_kwargs.update(
                is_melee=False,
                melee_teams_generated=False,
                max_participants=None,  # Team tournaments use team count, not player count
            )

        tournament = Tournament.objects.create(**tournament_kwargs)
        
        # Assign real courts from scenario's default court complex
        from tournaments.models import TournamentCourt
        try:
            if scenario_obj is None:
                scenario_obj = TournamentScenario.objects.get(name=scenario_key)
            if not scenario_obj.default_court_complex:
                raise ValueError(f"Scenario '{scenario['name']}' does not have a default court complex assigned")
            
            # Get available courts from the scenario's court complex
            available_courts = Court.objects.filter(
                courtcomplex=scenario_obj.default_court_complex,
                is_available=True
            ).order_by('name')[:num_courts]
            
            if available_courts.count() < num_courts:
                raise ValueError(f"Not enough courts available in {scenario_obj.default_court_complex.name}. Requested: {num_courts}, Available: {available_courts.count()}")
            
            # Assign courts to tournament
            for court in available_courts:
                TournamentCourt.objects.create(
                    tournament=tournament,
                    court=court
                )
            
            print(f"DEBUG: Assigned {available_courts.count()} courts from {scenario_obj.default_court_complex.name}")
        except Exception as e:
            print(f"ERROR: Failed to assign courts: {str(e)}")
            tournament.delete()
            raise
        
        # VS is not a staged tournament.  Its N independent pending Matches
        # are created only when the second team registers, so it must never
        # receive a generic Stage, Round, or bracket-generation configuration.
        if not is_vs_mode:
            # Only a normal Team Scenario copies its explicitly configured
            # Stage templates. Mêlée/Super Mêlée keep their established
            # single-stage generation behavior and VS remains stage-free.
            configured_team_stages = (
                list(scenario_obj.scenario_stages.order_by("stage_number"))
                if is_team_mode and scenario_obj is not None else []
            )
            if configured_team_stages:
                for stage_template in configured_team_stages:
                    Stage.objects.create(
                        tournament=tournament,
                        name=stage_template.name or f"Stage {stage_template.stage_number}",
                        stage_number=stage_template.stage_number,
                        format=stage_template.format,
                        num_qualifiers=stage_template.num_qualifiers,
                        num_rounds_in_stage=stage_template.num_rounds_in_stage,
                        num_matches_per_team=stage_template.num_matches_per_team,
                        third_place_playoff=(
                            stage_template.third_place_playoff
                            if stage_template.format == "knockout" else False
                        ),
                        is_complete=False,
                    )
            else:
                # Backwards-compatible default for every Scenario without
                # explicit Team Stage templates (including Mêlée variants).
                stage = Stage.objects.create(
                    tournament=tournament,
                    name="Main Stage",
                    stage_number=1,
                    format=scenario['tournament_type'],
                    num_qualifiers=1,
                    is_complete=False
                )

                if scenario['tournament_type'] == 'swiss':
                    stage.num_rounds_in_stage = scenario['num_rounds']
                else:  # round_robin
                    # Court count is never a Round Robin schedule-size input.
                    stage.num_matches_per_team = scenario.get('matches_per_team') or None
                stage.save()
        
        if funding is not None:
            from community.prize_services import reserve_prize
            from community.entry_services import create_entry_plan
            fee_units = funding.get("fee_units", 0)
            if funding["funding"] != "free":
                reserve_prize(tournament=tournament, **{k: v for k, v in funding.items() if k != "fee_units"})
            if fee_units:
                create_entry_plan(tournament=tournament, actor_id=funding["actor_id"],
                                  fee_units=fee_units, treasury_funded=funding["funding"] == "treasury")

        # No real court assignment needed for virtual courts
        
        # Use voucher if provided
        if not scenario['is_free'] and voucher_code:
            if USE_DYNAMIC_SCENARIOS:
                # Mark database voucher as used
                voucher.is_used = True
                voucher.used_at = timezone.now()
                voucher.used_for_tournament = tournament
                voucher.save()
                print(f"DEBUG: Marked voucher {voucher_code} as used for tournament {tournament.id}")
            else:
                # Mark hardcoded voucher as used
                VOUCHER_CODES[voucher_code]['used'] = True
        
        # Store creation info for success page
        real_courts = [{'name': court.name, 'number': idx+1} for idx, court in enumerate(available_courts)]
        
        request.session['simple_tournament_info'] = {
            'tournament_id': tournament.id,
            'tournament_name': tournament.name,
            'scenario': scenario['name'],
            'scenario_mode': scenario_mode,
            'format': f'VS Mode ({num_vs_matches} matches — format chosen at start)' if is_vs_mode else format_type.title(),
            'court_complex': scenario_obj.default_court_complex.name,
            'selected_courts': real_courts,
            'num_courts': num_courts,
            'start_date': start_datetime.strftime('%Y-%m-%d %H:%M'),
            'voucher_used': voucher_code if not scenario['is_free'] else None,
            'registration_link': f'/tournaments/{tournament.id}/',
            'management_link': f'/simple/manage/{tournament.id}/',
            'status': 'created',
        }
        
        from community.helper_rewards import capture_super_melee_creator
        capture_super_melee_creator(request, tournament)
        messages.success(request, f'Tournament "{tournament_name}" created successfully with {num_courts} courts from {scenario_obj.default_court_complex.name}!')
        return redirect('simple_creator_success')
        
    except Exception as e:
        messages.error(request, f'Error creating tournament: {str(e)}')
        return redirect('simple_creator_home')


def simple_creator_success(request):
    """Tournament creation success page with a real, absolute registration URL."""
    tournament_info = request.session.get('simple_tournament_info')
    if not tournament_info:
        return redirect('simple_creator_home')

    tournament_id = tournament_info['tournament_id']
    is_melee = tournament_info.get('scenario_mode') in ('melee', 'super_melee')
    # The same destination must appear in the field and in the copied link.
    # Other tournament types retain their existing tournament detail route.
    registration_path = reverse(
        'tournament_register_melee' if is_melee else 'tournament_detail',
        kwargs={'tournament_id': tournament_id},
    )
    host = request.get_host().split(':')[0].lower()
    if host in ('pfc.events', 'www.pfc.events'):
        # Avoid http on production when the request was proxied from HTTPS.
        registration_url = 'https://www.pfc.events' + registration_path
    else:
        registration_url = request.build_absolute_uri(registration_path)

    return render(request, 'simple_creator_success.html', {
        'tournament_info': tournament_info,
        'registration_url': registration_url,
    })


def _has_simple_tournament_management_access(request, tournament):
    """Return whether this request has the existing creator-session or staff access."""
    from community.entry_services import entry_plan
    from community.prize_creator import _player
    from community.market_services import is_manager
    plan = entry_plan(tournament)
    if plan:
        actor = _player(request)
        return bool(actor and (plan.organizer_id == actor.pk or is_manager(actor.pk)))
    if request.user.is_staff:
        return True
    tournament_info = request.session.get('simple_tournament_info') or {}
    return tournament_info.get('tournament_id') == tournament.id


def _simple_melee_registration_removal_is_open(tournament):
    """Mirror the existing pre-generation Mêlée registration lifecycle boundary."""
    return bool(
        tournament.is_melee
        and tournament.is_active
        and not tournament.melee_teams_generated
    )


def manage_tournament(request, tournament_id):
    """Tournament management page for game creator"""
    try:
        tournament = Tournament.objects.get(id=tournament_id)
        from tournaments.models import MeleePlayer, TournamentTeam

        is_melee_mode = tournament.is_melee

        if is_melee_mode:
            # Mêlée / Super Mêlée: show individual player registrations
            registered_players = MeleePlayer.objects.filter(tournament=tournament).select_related('player')
            registered_teams = None
            team_count = 0

            # Collect generated temporary Team PINs and their most recent
            # explicit Mêlée assignment roster. Under P4 these Teams correctly
            # have no Team.players membership.
            team_pins = []
            if tournament.melee_teams_generated:
                from tournaments.models import MeleeRoundAssignment

                current_assignment_round = (
                    tournament.rounds.filter(melee_assignments__isnull=False)
                    .order_by('-number', '-id')
                    .first()
                )
                players_by_team_id = {}
                if current_assignment_round is not None:
                    for assignment in MeleeRoundAssignment.objects.filter(
                        tournament=tournament,
                        round=current_assignment_round,
                        state=MeleeRoundAssignment.ASSIGNED,
                    ).select_related('player'):
                        players_by_team_id.setdefault(assignment.team_id, []).append(
                            assignment.player.name
                        )
                for registration in TournamentTeam.objects.filter(
                    tournament=tournament,
                    team__is_tournament_temp=True,
                ).select_related('team'):
                    team = registration.team
                    if team.pin:
                        team_pins.append({
                            'name': team.name,
                            'pin': team.pin,
                            'players': players_by_team_id.get(team.id, []),
                        })

            can_start = registered_players.count() >= 4 and not tournament.melee_teams_generated
            is_started = tournament.melee_teams_generated
        else:
            # Normal Team Tournament: show registered teams
            registered_players = None
            registered_teams = TournamentTeam.objects.filter(
                tournament=tournament, is_active=True
            ).select_related('team').prefetch_related('team__players')
            team_count = registered_teams.count()
            team_pins = []

            # For team tournaments, "started" means matches have been generated
            from matches.models import Match
            has_matches = Match.objects.filter(tournament=tournament).exists()
            can_start = team_count >= 2 and not has_matches
            is_started = has_matches

        # Determine scenario mode label
        if is_melee_mode:
            mode_label = 'Super Mêlée' if tournament.shuffle_players_after_round else 'Mêlée'
        else:
            mode_label = 'Team Tournament'

        from community.models import TournamentCheckIn
        checkin = TournamentCheckIn.objects.filter(tournament=tournament).first() if is_melee_mode else None
        context = {
            'tournament': tournament,
            'attendance_checkin': checkin,
            'can_manage_checkin': is_melee_mode and _has_simple_tournament_management_access(request, tournament),
            'is_melee_mode': is_melee_mode,
            'mode_label': mode_label,
            'registered_players': registered_players,
            'player_count': registered_players.count() if registered_players is not None else 0,
            'registered_teams': registered_teams,
            'team_count': team_count,
            'team_pins': team_pins,
            'can_start': can_start,
            'is_started': is_started,
            'can_remove_players': (
                _has_simple_tournament_management_access(request, tournament)
                and _simple_melee_registration_removal_is_open(tournament)
            ),
        }

        return render(request, 'simple_tournament_manage.html', context)

    except Tournament.DoesNotExist:
        messages.error(request, 'Tournament not found')
        return redirect('simple_creator_home')


@require_http_methods(["POST"])
@csrf_protect
def remove_simple_tournament_player(request, tournament_id, melee_player_id):
    """Remove one pre-start Mêlée registration without modifying the Player or Team."""
    from tournaments.models import MeleePlayer

    try:
        with transaction.atomic():
            tournament = Tournament.objects.select_for_update().get(id=tournament_id)
            if not _has_simple_tournament_management_access(request, tournament):
                messages.error(request, 'Tournament management access is required to remove a registration.')
                return redirect('manage_tournament', tournament_id=tournament.id)

            if not _simple_melee_registration_removal_is_open(tournament):
                messages.error(request, 'Player registration can no longer be removed after teams have been generated or registration has closed.')
                return redirect('manage_tournament', tournament_id=tournament.id)

            registration = MeleePlayer.objects.select_for_update().select_related('player').filter(
                id=melee_player_id,
                tournament=tournament,
            ).first()
            if registration is None:
                messages.error(request, 'Player registration was not found for this tournament.')
                return redirect('manage_tournament', tournament_id=tournament.id)

            # A generated assignment is a defensive lifecycle boundary even if
            # the tournament flag has not yet been refreshed by another process.
            if registration.assigned_team_id is not None:
                messages.error(request, 'Player registration can no longer be removed after teams have been generated.')
                return redirect('manage_tournament', tournament_id=tournament.id)

            from community.models import TournamentCheckIn
            if TournamentCheckIn.objects.filter(tournament=tournament, closed_at__isnull=True).exists():
                messages.info(request, 'Use the active tournament check-in to manage attendance.')
                return redirect('tournament_checkin_manage', tournament_id=tournament.id)
            player_name = registration.player.name
            registration.delete()

        messages.success(request, f'{player_name} was removed from this tournament registration.')
    except Tournament.DoesNotExist:
        messages.error(request, 'Tournament not found')
        return redirect('simple_creator_home')

    return redirect('manage_tournament', tournament_id=tournament_id)


def start_tournament(request, tournament_id):
    """Start tournament - generate teams and matches automatically"""
    if request.method != 'POST':
        return redirect('manage_tournament', tournament_id=tournament_id)

    try:
        tournament = Tournament.objects.get(id=tournament_id)

        from community.entry_services import entry_plan
        from community.models import TournamentCheckIn
        if (entry_plan(tournament) or TournamentCheckIn.objects.filter(tournament=tournament).exists()) and not _has_simple_tournament_management_access(request, tournament):
            messages.error(request, 'Tournament management access is required.')
            return redirect('manage_tournament', tournament_id=tournament_id)

        if tournament.is_melee:
            # ---- Mêlée / Super Mêlée path ----
            if tournament.melee_teams_generated:
                messages.error(request, 'Tournament has already been started')
                return redirect('manage_tournament', tournament_id=tournament_id)

            # Determine draft algorithm from scenario
            scenarios = get_available_scenarios()
            # Try to find the matching scenario by name fragment
            scenario = None
            for key, s in scenarios.items():
                if key in tournament.name or s.get('name', '') in tournament.name:
                    scenario = s
                    break
            scenario_draft_type = scenario.get('draft_type', 'balance') if scenario else 'balance'
            algorithm = normalize_melee_draft_algorithm(scenario_draft_type)

            try:
                teams_created = tournament.generate_melee_teams(algorithm)
                if teams_created > 0:
                    matches_created = tournament.generate_matches()
                    if matches_created and matches_created > 0:
                        messages.success(request, f'Tournament started! Generated {teams_created} teams and {matches_created} matches.')
                    else:
                        messages.warning(request, f'Teams generated ({teams_created}) but no matches created. Check tournament configuration.')
                else:
                    messages.error(request, 'Failed to generate teams. Please check player registrations.')
            except Exception as e:
                messages.error(request, f'Error generating teams: {str(e)}')

        else:
            # ---- Normal Team Tournament path ----
            if tournament.format == 'independent_games':
                messages.info(
                    request,
                    'VS Independent Games does not use generic tournament generation. '
                    'Its pending matches are created when the second team registers.'
                )
                return redirect('manage_tournament', tournament_id=tournament_id)

            from matches.models import Match
            if Match.objects.filter(tournament=tournament).exists():
                messages.error(request, 'Tournament has already been started (matches exist)')
                return redirect('manage_tournament', tournament_id=tournament_id)

            from tournaments.models import TournamentTeam
            team_count = TournamentTeam.objects.filter(tournament=tournament, is_active=True).count()
            if team_count < 2:
                messages.error(request, f'Need at least 2 registered teams to start. Currently: {team_count}')
                return redirect('manage_tournament', tournament_id=tournament_id)

            try:
                matches_created = tournament.generate_matches()
                if matches_created and matches_created > 0:
                    messages.success(request, f'Tournament started! Generated {matches_created} matches for {team_count} teams.')
                else:
                    messages.warning(request, 'No matches were created. Check tournament stage configuration.')
            except Exception as e:
                messages.error(request, f'Error generating matches: {str(e)}')

        return redirect('manage_tournament', tournament_id=tournament_id)

    except Tournament.DoesNotExist:
        messages.error(request, 'Tournament not found')
        return redirect('simple_creator_home')
    except Exception as e:
        messages.error(request, f'Error starting tournament: {str(e)}')
        return redirect('manage_tournament', tournament_id=tournament_id)


@require_http_methods(["GET"])
def get_available_courts(request):
    """AJAX endpoint to get available courts for a court complex"""
    complex_id = request.GET.get('complex_id')
    if not complex_id:
        return JsonResponse({'error': 'Complex ID required'}, status=400)
    
    try:
        court_complex = CourtComplex.objects.get(id=complex_id)
        available_courts = Court.objects.filter(
            courtcomplex=court_complex,
            is_available=True
        ).values('id', 'name', 'number')
        
        return JsonResponse({
            'success': True,
            'courts': list(available_courts),
            'count': len(available_courts)
        })
    except CourtComplex.DoesNotExist:
        return JsonResponse({'error': 'Court complex not found'}, status=404)


@require_http_methods(["POST"])
def validate_voucher(request):
    """AJAX endpoint to validate voucher codes"""
    voucher_code = request.POST.get('voucher_code', '').strip()
    scenario = request.POST.get('scenario', '')
    
    if not voucher_code:
        return JsonResponse({'error': 'Voucher code required'}, status=400)
    
    if voucher_code not in VOUCHER_CODES:
        return JsonResponse({'error': 'Invalid voucher code'}, status=400)
    
    voucher = VOUCHER_CODES[voucher_code]
    if voucher['used']:
        return JsonResponse({'error': 'Voucher code already used'}, status=400)
    
    if voucher['scenario'] != scenario:
        return JsonResponse({'error': 'Voucher not valid for this scenario'}, status=400)
    
    return JsonResponse({'success': True, 'message': 'Valid voucher code'})


def cleanup_empty_mele_teams(request, tournament_id):
    """Admin action to cleanup empty MELE teams for a tournament"""
    if not request.user.is_staff:
        messages.error(request, 'Admin access required')
        return redirect('simple_creator_home')
    
    import logging as _logging
    _cc_logger = _logging.getLogger('pfc_core')
    try:
        tournament = Tournament.objects.get(id=tournament_id)
        
        # Step 1: restore only a genuine legacy transfer. P4 Mêlée Players
        # remain affiliated with their normal Team throughout and need no
        # restoration before temporary competition Team cleanup.
        if tournament.is_melee:
            tournament.restore_melee_players_to_original_teams()
        
        # Step 2: P4 Teams intentionally have no Team.players membership.
        # Delete only a Team that is provably absent from Match/MRA history.
        from tournaments.melee_lifecycle import delete_unreferenced_temporary_teams
        deleted_count, skipped_count = delete_unreferenced_temporary_teams(tournament)
        
        if skipped_count:
            messages.warning(
                request,
                f'Deleted {deleted_count} empty temp teams from "{tournament.name}". '
                f'{skipped_count} team(s) were retained because tournament history references them.'
            )
        else:
            messages.success(request, f'Deleted {deleted_count} empty temp teams from tournament "{tournament.name}"')
        
    except Tournament.DoesNotExist:
        messages.error(request, 'Tournament not found')
    except Exception as e:
        messages.error(request, f'Error cleaning up teams: {str(e)}')
    
    return redirect('simple_creator_home')
