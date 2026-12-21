from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import ensure_csrf_cookie
from django.template.loader import render_to_string
from django.db import models, transaction
import json
from .models import Tournament, TournamentTeam, Round, Bracket
from .forms import TournamentForm, TeamAssignmentForm
from matches.models import Match
from teams.models import Team
import random
import math

def is_staff(user):
    return user.is_staff

# ── VS final sheet QR acceptance, independent from per-game validation ──

@require_POST
def vs_sheet_qr_resolve(request, encounter_id):
    """Reuse PFC's existing HMAC card verification; hand off one-use QR proof."""
    from django.utils import timezone
    from friendly_games.models import PlayerCodename
    from pfc_core.qr_utils import verify_player_token
    from .models import VSEncounter
    from .sheet_attestation import qr_role, sheet_status

    encounter = get_object_or_404(
        VSEncounter.objects.select_related("team1", "team2", "tournament"),
        pk=encounter_id,
    )
    request.session.pop("vs_sheet_qr_proof", None)
    request.session.modified = True
    if not sheet_status(encounter)["ready"] or encounter.sheet_issued_at:
        return JsonResponse({"ok": False, "error": "Το φύλλο δεν είναι διαθέσιμο για επικύρωση."}, status=409)
    try:
        data = json.loads(request.body.decode("utf-8"))
        token = data.get("token", "")
    except (ValueError, UnicodeDecodeError, AttributeError):
        return JsonResponse({"ok": False, "error": "Μη έγκυρο αίτημα QR."}, status=400)
    player_id = verify_player_token(token)
    if player_id is None:
        return JsonResponse({"ok": False, "error": "Μη έγκυρη κάρτα PFC."}, status=403)
    person = PlayerCodename.objects.select_related("player__team").filter(
        player_id=player_id
    ).first()
    if person is None:
        return JsonResponse({"ok": False, "error": "Η κάρτα δεν αντιστοιχεί σε παίκτη PFC."}, status=403)
    player = person.player
    role = qr_role(encounter, player)
    if not role:
        return JsonResponse({"ok": False, "error": "Ο παίκτης δεν ανήκει στις ομάδες VS."}, status=403)
    if role in sheet_status(encounter)["records"]:
        return JsonResponse({"ok": False, "error": "Η πλευρά αυτή έχει ήδη επικυρώσει."}, status=409)
    # Neither a client-supplied identity nor a claimed role can authorize the
    # final POST. The QR identity remains only in this browser's session.
    request.session["vs_sheet_qr_proof"] = {
        "encounter_id": encounter.pk,
        "player_id": player.pk,
        "issued": int(timezone.now().timestamp()),
    }
    request.session.modified = True
    labels = {
        "team1": "Ομάδα Α", "team2": "Ομάδα Β",
        "referee": "Διαιτητής (χωρίς πιστοποίηση)",
    }
    return JsonResponse({
        "ok": True, "player_name": player.name,
        "team_name": player.team.name, "role_name": labels[role],
    })


@require_POST
def vs_sheet_attest(request, encounter_id):
    """Consume one scoped QR scan; atomically freeze PDF after the last one."""
    from django.utils import timezone
    from teams.models import Player
    from .models import VSEncounter
    from .sheet_attestation import attest_and_maybe_freeze

    # The client may submit *remarks only*, never identity or affiliation.
    # Empty remarks mean affirmative acceptance without additional observations.
    if "application/json" in (request.content_type or ""):
        try:
            data = json.loads(request.body.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"ok": False, "error": "Μη έγκυρες παρατηρήσεις."}, status=400)
        remarks = data.get("remarks", "")
    else:
        remarks = request.POST.get("remarks", "")
    if not isinstance(remarks, str) or len(remarks) > 1000:
        return JsonResponse(
            {"ok": False, "error": "Οι παρατηρήσεις δεν μπορούν να ξεπερνούν τους 1000 χαρακτήρες."},
            status=400,
        )

    proof = request.session.pop("vs_sheet_qr_proof", None)
    request.session.modified = True
    if not isinstance(proof, dict) or proof.get("encounter_id") != encounter_id:
        return JsonResponse({"ok": False, "error": "Σάρωσε πρώτα μια κάρτα QR."}, status=403)
    issued = proof.get("issued")
    if not isinstance(issued, int) or not (0 <= timezone.now().timestamp() - issued <= 180):
        return JsonResponse({"ok": False, "error": "Η σάρωση έληξε. Δοκίμασε ξανά."}, status=403)
    with transaction.atomic():
        encounter = get_object_or_404(
            VSEncounter.objects.select_for_update().select_related(
                "team1", "team2", "tournament",
            ), pk=encounter_id,
        )
        player = Player.objects.select_related("team").filter(
            pk=proof.get("player_id")
        ).first()
        if player is None:
            return JsonResponse({"ok": False, "error": "Η κάρτα δεν αναγνωρίζεται."}, status=403)
        try:
            role, frozen = attest_and_maybe_freeze(encounter, player, remarks=remarks)
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=409)
    return JsonResponse({
        "ok": True, "role": role, "issued": frozen,
        "message": "Το φύλλο εκδόθηκε." if frozen else "Η επικύρωση καταγράφηκε.",
    })


@require_POST
@user_passes_test(is_staff)
def vs_sheet_referee_setting(request, encounter_id):
    """Staff set referee requirement before the first acceptance."""
    from .models import VSEncounter
    from .sheet_attestation import ready_for_sheet
    enabled = request.POST.get("enabled") == "on"
    with transaction.atomic():
        encounter = get_object_or_404(
            VSEncounter.objects.select_for_update(), pk=encounter_id,
        )
        if not ready_for_sheet(encounter):
            from django.http import HttpResponse
            return HttpResponse("Πρώτα πρέπει να ολοκληρωθούν τα παιχνίδια.", status=409)
        if encounter.sheet_issued_at is not None or encounter.sheet_attestations.exists():
            from django.http import HttpResponse
            return HttpResponse("Ο ορισμός διαιτητή κλείδωσε με την πρώτη επικύρωση.", status=409)
        encounter.sheet_referee_required = enabled
        encounter.save(update_fields=["sheet_referee_required", "updated_at"])
    messages.success(request, "Η απαίτηση επικύρωσης διαιτητή ενημερώθηκε.")
    return redirect("vs_encounter_detail", encounter_id=encounter_id)


# Removed login_required decorator
def tournament_list(request):
    """View for listing all tournaments — mobile-friendly directory with search."""
    query = request.GET.get('q', '').strip()

    active_qs = Tournament.objects.filter(is_active=True, is_archived=False)
    archived_qs = Tournament.objects.filter(is_archived=True)

    if query:
        active_qs = active_qs.filter(name__icontains=query)
        archived_qs = archived_qs.filter(name__icontains=query)

    # Newest start_date first within each section
    active_tournaments = active_qs.order_by('-start_date')
    archived_tournaments = archived_qs.order_by('-start_date')

    context = {
        'active_tournaments': active_tournaments,
        'archived_tournaments': archived_tournaments,
        'query': query,
    }
    return render(request, 'tournaments/tournament_list.html', context)

# Removed login_required decorator
def tournament_detail(request, tournament_id):
    """View for displaying tournament details"""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    rounds = tournament.rounds.all().order_by('number')
    teams = list(tournament.teams.all())
    if tournament.is_melee and tournament.melee_teams_generated:
        from .models import MeleeRoundAssignment

        roster_round = (
            tournament.rounds.filter(melee_assignments__isnull=False)
            .order_by('-number', '-id')
            .first()
        )
        roster_counts = {}
        if roster_round is not None:
            for row in MeleeRoundAssignment.objects.filter(
                tournament=tournament,
                round=roster_round,
                state=MeleeRoundAssignment.ASSIGNED,
            ).values('team_id').annotate(count=models.Count('id')):
                roster_counts[row['team_id']] = row['count']
        for team in teams:
            team.display_player_count = roster_counts.get(team.id, 0)
    else:
        for team in teams:
            team.display_player_count = team.players.count()
    
    is_vs_mode = bool((tournament.allowed_match_types or {}).get('vs_mode'))
    vs_encounter = tournament.vs_encounters.first() if is_vs_mode else None
    if is_vs_mode:
        from .sheet_attestation import sheet_status
        vs_encounter_one = tournament.vs_encounters.first()
        vs_report_ready = bool(
            vs_encounter_one and sheet_status(vs_encounter_one)["locked"]
        )
        can_edit_notes = bool(
            request.user.is_authenticated and request.user.is_staff
            and not tournament.vs_encounters.filter(sheet_attestations__isnull=False).exists()
            and not tournament.vs_encounters.filter(sheet_issued_at__isnull=False).exists()
        )
    else:
        vs_report_ready = False
        can_edit_notes = False
    context = {
        'tournament': tournament,
        'rounds': rounds,
        'teams': teams,
        'is_vs_mode': is_vs_mode,
        'vs_encounter': vs_encounter,
        'vs_report_ready': vs_report_ready,
        'can_edit_report_notes': can_edit_notes,
    }
    from cert_ratings.peta_display import tournament_travel_points
    context['peta_travel'] = tournament_travel_points(tournament)
    return render(request, 'tournaments/tournament_detail.html', context)

@require_GET
def tournament_report_pdf(request, tournament_id):
    """Read-only on-demand report; only VS is supported in this release."""
    from django.http import Http404, HttpResponse
    from .models import VSEncounter
    from .sheet_attestation import sheet_status
    tournament = get_object_or_404(Tournament, pk=tournament_id)
    if not (tournament.allowed_match_types or {}).get("vs_mode"):
        raise Http404("Tournament report is not enabled for this format")
    encounters = list(VSEncounter.objects.filter(tournament=tournament))
    if len(encounters) != 1:
        return HttpResponse("Απαιτείται συγκεκριμένη αναμέτρηση VS.", status=409)
    encounter = encounters[0]
    if not sheet_status(encounter)["locked"]:
        return HttpResponse(
            "Το τελικό PDF εκδίδεται αφού επικυρώσουν και οι δύο ομάδες "
            "και, αν έχει δηλωθεί, ο διαιτητής.",
            content_type="text/plain; charset=utf-8", status=409,
        )
    return HttpResponse(
        bytes(encounter.sheet_pdf), content_type="application/pdf",
        headers={"Content-Disposition":
                 f'attachment; filename="PFC_VS_Tournament_{tournament.pk}.pdf"'},
    )


@user_passes_test(is_staff)
@require_POST
def update_tournament_report_notes(request, tournament_id):
    """Staff-only text for the printed report; never attests referee identity."""
    tournament = get_object_or_404(Tournament, pk=tournament_id)
    if not (tournament.allowed_match_types or {}).get("vs_mode"):
        from django.http import Http404
        raise Http404("Report notes unavailable")
    notes = request.POST.get("report_notes", "")
    if len(notes) > 2000:
        from django.http import HttpResponseBadRequest
        return HttpResponseBadRequest("Maximum 2000 characters")
    if tournament.vs_encounters.filter(sheet_attestations__isnull=False).exists() or tournament.vs_encounters.filter(sheet_issued_at__isnull=False).exists():
        from django.http import HttpResponse
        return HttpResponse("Οι παρατηρήσεις κλειδώνουν μετά την πρώτη επικύρωση.", status=409)
    tournament.report_notes = notes
    tournament.save(update_fields=["report_notes", "updated_at"])
    messages.success(request, "Report notes saved.")
    return redirect("tournament_detail", tournament_id=tournament.id)


@user_passes_test(is_staff)
def tournament_create(request):
    """View for creating a new tournament (staff only)"""
    if request.method == 'POST':
        form = TournamentForm(request.POST)
        if form.is_valid():
            tournament = form.save()
            
            # Import the update_tournament_leaderboard function
            from leaderboards.views import update_tournament_leaderboard
            
            # Create and initialize leaderboard
            update_tournament_leaderboard(tournament)
            
            messages.success(request, f'Tournament "{tournament.name}" created successfully.')
            return redirect('tournament_assign_teams', tournament_id=tournament.id)
    else:
        form = TournamentForm()
    
    context = {
        'form': form,
        'title': 'Create Tournament',
    }
    return render(request, 'tournaments/tournament_form.html', context)

@user_passes_test(is_staff)
def tournament_update(request, tournament_id):
    """View for updating an existing tournament (staff only)"""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    if request.method == 'POST':
        form = TournamentForm(request.POST, instance=tournament)
        if form.is_valid():
            tournament = form.save()
            
            # Import the update_tournament_leaderboard function
            from leaderboards.views import update_tournament_leaderboard
            
            # Update leaderboard
            update_tournament_leaderboard(tournament)
            
            messages.success(request, f'Tournament "{tournament.name}" updated successfully.')
            return redirect('tournament_detail', tournament_id=tournament.id)
    else:
        form = TournamentForm(instance=tournament)
    
    context = {
        'form': form,
        'tournament': tournament,
        'title': 'Update Tournament',
    }
    return render(request, 'tournaments/tournament_form.html', context)

@user_passes_test(is_staff)
def tournament_assign_teams(request, tournament_id):
    """View for assigning teams to a tournament (staff only)"""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    # For Mêlée tournaments, redirect to team generation or detail page
    if tournament.is_melee:
        if not tournament.melee_teams_generated:
            messages.info(request, f'This is a Mêlée tournament. Teams will be generated automatically from individual player registrations.')
            return redirect('tournament_generate_melee_teams', tournament_id=tournament.id)
        else:
            messages.info(request, f'Teams for this Mêlée tournament have already been generated.')
            return redirect('tournament_detail', tournament_id=tournament.id)
    
    if request.method == 'POST':
        form = TeamAssignmentForm(tournament, request.POST)
        if form.is_valid():
            form.save()
            
            # Import the update_tournament_leaderboard function
            from leaderboards.views import update_tournament_leaderboard
            
            # Update leaderboard after team assignment
            update_tournament_leaderboard(tournament)
            
            messages.success(request, f'Teams assigned to "{tournament.name}" successfully.')
            return redirect('tournament_detail', tournament_id=tournament.id)
    else:
        form = TeamAssignmentForm(tournament)
    
    context = {
        'form': form,
        'tournament': tournament,
    }
    return render(request, 'tournaments/team_assignment_form.html', context)

@user_passes_test(is_staff)
def tournament_archive(request, tournament_id):
    """View for archiving a tournament (staff only)"""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    tournament.is_active = False
    tournament.is_archived = True
    tournament.save()
    
    messages.success(request, f'Tournament "{tournament.name}" has been archived.')
    return redirect('tournament_list')

@user_passes_test(is_staff)
def generate_matches(request, tournament_id):
    """View for generating matches based on tournament format (staff only)"""
    tournament = get_object_or_404(Tournament, id=tournament_id)

    # Independent Games is intentionally non-algorithmic. Its pending matches
    # are created by the second-team registration service, never by a generic
    # Knockout, Round Robin, Swiss, or staged generation path.
    if tournament.format == 'independent_games':
        messages.info(
            request,
            'Independent Games matches are created automatically when the second team registers. '
            'Generic match generation is not used for VS.'
        )
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    # For Mêlée tournaments, ensure teams have been generated first
    if tournament.is_melee and not tournament.melee_teams_generated:
        messages.error(request, f'Cannot generate matches for Mêlée tournament "{tournament.name}" until teams are generated from player registrations.')
        return redirect('tournament_generate_melee_teams', tournament_id=tournament.id)
    
    # Check if tournament has any teams
    if not tournament.teams.exists():
        if tournament.is_melee:
            messages.error(request, f'No teams available for Mêlée tournament "{tournament.name}". Please generate teams from player registrations first.')
            return redirect('tournament_generate_melee_teams', tournament_id=tournament.id)
        else:
            messages.error(request, f'No teams assigned to tournament "{tournament.name}". Please assign teams first.')
            return redirect('tournament_assign_teams', tournament_id=tournament.id)
    
    if tournament.format == 'round_robin':
        matches_created = tournament.generate_matches()
        if matches_created:
            messages.success(request, f'Round-robin playing Round generated for "{tournament.name}".')
        else:
            messages.info(request, f'No new Round-robin Match rows were created for "{tournament.name}".')
    
    elif tournament.format == 'knockout':
        _generate_knockout_matches(tournament)
        messages.success(request, f'Knockout matches generated for "{tournament.name}".')
    
    elif tournament.format == 'swiss':
        _generate_swiss_matches(tournament)
        messages.success(request, f'Swiss system matches generated for "{tournament.name}".')
    
    elif tournament.format == 'smart_swiss':
        _generate_swiss_matches(tournament)
        messages.success(request, f'Smart Swiss system matches generated for "{tournament.name}".')
    
    elif tournament.format == 'multi_stage':
        matches_created = tournament.generate_matches()
        if matches_created:
            messages.success(request, f'First configured Stage Round generated for "{tournament.name}".')
        else:
            messages.info(request, f'No new Stage Match rows were created for "{tournament.name}".')
    
    else:
        messages.error(request, f'Unknown tournament format: {tournament.format}')
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    # Import the update_tournament_leaderboard function
    from leaderboards.views import update_tournament_leaderboard
    
    # Update leaderboard after generating matches
    update_tournament_leaderboard(tournament)
    
    return redirect('tournament_detail', tournament_id=tournament.id)

def _generate_round_robin_matches(tournament):
    """Compatibility wrapper for the authoritative one-Round RR generator."""

    return tournament.generate_matches()

def _generate_knockout_matches(tournament):
    """Generate matches for a knockout tournament"""
    teams = list(tournament.teams.all())
    random.shuffle(teams)  # Random seeding
    
    # Calculate number of rounds needed
    num_teams = len(teams)
    num_rounds = math.ceil(math.log2(num_teams))
    
    # Create rounds
    for round_num in range(1, num_rounds + 1):
        round_obj, created = Round.objects.get_or_create(
            tournament=tournament,
            number=round_num
        )
    
    # First round matches
    first_round = Round.objects.get(tournament=tournament, number=1)
    matches_in_first_round = 2 ** (num_rounds - 1)
    byes = matches_in_first_round * 2 - num_teams
    
    for i in range(matches_in_first_round):
        position = i + 1
        bracket, created = Bracket.objects.get_or_create(
            tournament=tournament,
            round=first_round,
            position=position
        )
        
        # If we have enough teams for this match
        if i < (num_teams - byes) // 2:
            team1 = teams[i * 2]
            team2 = teams[i * 2 + 1]
            
            Match.objects.create(
                tournament=tournament,
                round=first_round,
                bracket=bracket,
                team1=team1,
                team2=team2,
                status='pending',
                time_limit_minutes=tournament.default_time_limit_minutes
            )
        # If one team gets a bye
        elif i < num_teams - byes:
            team1 = teams[i + (num_teams - byes) // 2]
            
            # Create brackets for subsequent rounds
            current_bracket = bracket
            for round_num in range(2, num_rounds + 1):
                next_round = Round.objects.get(tournament=tournament, number=round_num)
                next_position = math.ceil(current_bracket.position / 2)
                
                next_bracket, created = Bracket.objects.get_or_create(
                    tournament=tournament,
                    round=next_round,
                    position=next_position
                )
                
                current_bracket = next_bracket

def _generate_swiss_matches(tournament):
    """Generate matches for a Swiss system tournament"""
    teams = list(tournament.teams.all())
    random.shuffle(teams)  # Random initial pairing
    
    # Create first round
    round_obj, created = Round.objects.get_or_create(
        tournament=tournament,
        number=1
    )
    
    # Generate matches for first round
    for i in range(0, len(teams), 2):
        # If we have an odd number of teams, the last team gets a bye
        if i + 1 >= len(teams):
            break
            
        team1 = teams[i]
        team2 = teams[i + 1]
        
        Match.objects.create(
            tournament=tournament,
            round=round_obj,
            team1=team1,
            team2=team2,
            status='pending',
            time_limit_minutes=tournament.default_time_limit_minutes
        )
    
    # For subsequent rounds, matches will be generated after previous round results are in


# Subteam Registration Views
from .subteam_forms import SubteamRegistrationForm, QuickTeamRegistrationForm
from teams.subteam_service import get_tournament_subteam_options

def tournament_register(request, tournament_id):
    """
    Public view for teams to register for tournaments with subteam options
    """
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    if not tournament.is_active:
        messages.error(request, "This tournament is no longer accepting registrations.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    if request.method == 'POST':
        # Check if this is a PIN-based registration
        if 'team_pin' in request.POST:
            # Validate PIN and check for subteam options
            pin_form = QuickTeamRegistrationForm(tournament, request.POST)
            if pin_form.is_valid():
                team = pin_form.cleaned_data['team']
                
                # Check if team can create subteams
                subteam_options = get_tournament_subteam_options(team, tournament)
                
                if subteam_options['has_subteam_options']:
                    # Redirect to choice page instead of auto-registering
                    from django.http import HttpResponseRedirect
                    from django.urls import reverse
                    url = reverse('tournament_register_choice', kwargs={'tournament_id': tournament_id})
                    return HttpResponseRedirect(f'{url}?pin={team.pin}')
                else:
                    # Only auto-register if no subteam options exist.  Persist
                    # through the centralized registration eligibility service.
                    from .registration_services import (
                        TournamentRegistrationEligibilityError,
                        register_team_for_tournament,
                    )
                    try:
                        tournament_team, _, _ = register_team_for_tournament(
                            team=team,
                            tournament=tournament,
                            voucher_code=request.POST.get('voucher_code', ''),
                        )
                    except TournamentRegistrationEligibilityError as exc:
                        messages.error(request, ' '.join(exc.messages))
                        return redirect('tournament_register', tournament_id=tournament.id)
                    messages.success(
                        request,
                        f"Team '{tournament_team.team.name}' successfully registered for {tournament.name}!"
                    )
                    return redirect('tournament_detail', tournament_id=tournament.id)
        else:
            # This should not happen in normal flow, redirect to PIN entry
            messages.error(request, "Please enter your team PIN to continue.")
            return redirect('tournament_register', tournament_id=tournament.id)
    else:
        # Auto-fill team PIN if player is logged in
        from teams.utils import get_team_info_from_session
        team_info = get_team_info_from_session(request)
        
        if team_info:
            # Pre-fill the PIN field
            pin_form = QuickTeamRegistrationForm(tournament, initial={'team_pin': team_info['team_pin']})
        else:
            pin_form = QuickTeamRegistrationForm(tournament)
    
    # Get team info for display
    from teams.utils import get_team_info_from_session
    team_info = get_team_info_from_session(request)
    
    context = {
        'tournament': tournament,
        'form': pin_form,
        'registration_type': 'pin_entry',
        'team_info': team_info
    }
    return render(request, 'tournaments/tournament_register.html', context)

def tournament_register_subteams(request, tournament_id):
    """
    View for teams to register with subteam configuration
    """
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    # Get team from PIN (should be in session or passed as parameter)
    team_pin = request.GET.get('pin') or request.session.get('registration_team_pin')
    if not team_pin:
        messages.error(request, "Please enter your team PIN first.")
        return redirect('tournament_register', tournament_id=tournament.id)
    
    try:
        # Eligibility: not archived, not temp.
        # Public-page visibility (profile_type) is separate from tournament eligibility.
        team = Team.objects.get(
            pin=team_pin,
            is_archived=False,
            is_tournament_temp=False,
        )
    except Team.DoesNotExist:
        messages.error(request, "Invalid team PIN.")
        return redirect('tournament_register', tournament_id=tournament.id)
    
    # Check if team is already registered
    if TournamentTeam.objects.filter(tournament=tournament, team=team).exists():
        messages.warning(request, f"Team '{team.name}' is already registered for this tournament.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    if request.method == 'POST':
        form = SubteamRegistrationForm(tournament, team, request.POST)
        if form.is_valid():
            result = form.save()
            
            if result['success']:
                # Create success message with details
                created_count = len(result['created_subteams'])
                reused_count = len(result['reused_subteams'])
                total_registered = len(result['registered_teams'])
                
                message_parts = [f"Successfully registered {total_registered} subteam(s) for {tournament.name}!"]
                
                if created_count > 0:
                    message_parts.append(f"Created {created_count} new subteam(s)")
                if reused_count > 0:
                    message_parts.append(f"Reused {reused_count} existing subteam(s)")
                
                messages.success(request, " | ".join(message_parts))
                
                # Clear session data
                if 'registration_team_pin' in request.session:
                    del request.session['registration_team_pin']
                
                return redirect('tournament_detail', tournament_id=tournament.id)
            else:
                for error in result['errors']:
                    messages.error(request, error)
    else:
        form = SubteamRegistrationForm(tournament, team)
        # Store PIN in session for form processing
        request.session['registration_team_pin'] = team_pin
    
    # Get subteam options for display
    subteam_options = get_tournament_subteam_options(team, tournament)
    
    context = {
        'tournament': tournament,
        'team': team,
        'form': form,
        'subteam_options': subteam_options,
        'registration_type': 'subteam_config'
    }
    return render(request, 'tournaments/tournament_register.html', context)

def tournament_register_choice(request, tournament_id):
    """
    View to let teams choose between simple registration or subteam registration
    """
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    # Get team from PIN
    team_pin = request.GET.get('pin')
    if not team_pin:
        messages.error(request, "Please enter your team PIN first.")
        return redirect('tournament_register', tournament_id=tournament.id)
    
    try:
        # Eligibility: not archived, not temp.
        # Public-page visibility (profile_type) is separate from tournament eligibility.
        team = Team.objects.get(
            pin=team_pin,
            is_archived=False,
            is_tournament_temp=False,
        )
    except Team.DoesNotExist:
        messages.error(request, "Invalid team PIN.")
        return redirect('tournament_register', tournament_id=tournament.id)
    
    # Check if team is already registered
    if TournamentTeam.objects.filter(tournament=tournament, team=team).exists():
        messages.warning(request, f"Team '{team.name}' is already registered for this tournament.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    # Get subteam options for display
    subteam_options = get_tournament_subteam_options(team, tournament)
    
    context = {
        'tournament': tournament,
        'team': team,
        'subteam_options': subteam_options,
        'registration_type': 'choice'
    }
    return render(request, 'tournaments/tournament_register.html', context)



def _tournament_overview_context(tournament):
    """Build the read-only, batched spectator projection for one Tournament."""
    from .overview_cards import build_tournament_overview_cards

    overview_cards, current_end_actions = build_tournament_overview_cards(tournament)
    return {
        'tournament': tournament,
        'overview_cards': overview_cards,
        'current_end_actions': current_end_actions,
        'total_matches': len(overview_cards),
        'has_active_matches': bool(overview_cards),
    }


def tournament_overview(request, tournament_id):
    """Render the Tournament's read-only, real-time spectator Overview."""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    return render(
        request,
        'tournaments/tournament_overview.html',
        _tournament_overview_context(tournament),
    )


@require_GET
def tournament_overview_cards(request, tournament_id):
    """Return a fresh card structure after a Match-set transition only."""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    context = _tournament_overview_context(tournament)
    return JsonResponse({
        'html': render_to_string(
            'tournaments/partials/tournament_overview_cards.html',
            context,
            request=request,
        ),
        'current_end_actions': context['current_end_actions'],
        'total_matches': context['total_matches'],
    })


# Mêlée Mode Views
def tournament_register_melee(request, tournament_id):
    """View for individual player registration in Mêlée tournaments.
    Player identity is resolved from the current session — no manual codename entry.
    """
    from friendly_games.models import PlayerCodename
    from .models import MeleePlayer
    from .registration_services import (
        TournamentRegistrationEligibilityError,
        register_melee_player_for_tournament,
    )

    tournament = get_object_or_404(Tournament, id=tournament_id)

    # ── Guard: must be a Mêlée tournament ──────────────────────────────────────
    if not tournament.is_melee:
        messages.error(request, "This tournament is not configured for Mêlée mode.")
        return redirect('tournament_detail', tournament_id=tournament.id)

    # ── Guard: still accepting registrations ───────────────────────────────────
    if not tournament.is_active:
        messages.error(request, "This tournament is no longer accepting registrations.")
        return redirect('tournament_detail', tournament_id=tournament.id)

    # ── Guard: teams not yet generated ─────────────────────────────────────────
    if tournament.melee_teams_generated:
        messages.error(request, "Registration is closed. Teams have already been generated.")
        return redirect('tournament_detail', tournament_id=tournament.id)

    # ── Resolve player from session ────────────────────────────────────────────
    session_codename = request.session.get('player_codename')
    session_player = None
    already_registered = False

    if session_codename:
        try:
            pc = PlayerCodename.objects.select_related('player').get(
                codename=session_codename.upper()
            )
            session_player = pc.player
            already_registered = MeleePlayer.objects.filter(
                tournament=tournament, player=session_player
            ).exists()
        except PlayerCodename.DoesNotExist:
            session_player = None

    from community.entry_services import entry_plan
    paid_entry = entry_plan(tournament)

    # ── Handle POST (one-tap registration or QR registration) ───────────────────
    if request.method == 'POST':
        if request.POST.get('action') == 'withdraw_guarantee':
            from community.entry_services import withdraw_guarantee
            from community.services import EconomyError
            if not session_player or not paid_entry or not paid_entry.is_guarantee:
                messages.error(request, 'Participation Guarantee withdrawal is not available.')
            else:
                try:
                    withdraw_guarantee(tournament.pk, session_player.pk)
                    messages.success(request, 'Registration cancelled and guarantee released.')
                except EconomyError as exc:
                    messages.error(request, str(exc))
            return redirect('tournament_register_melee', tournament_id=tournament.id)
        voucher_code = request.POST.get('voucher_code', '')
        # ── QR branch: register a player whose QR card was just scanned ──────────
        _qr_player_id = request.session.pop('qr_resolved_melee_player_id', None)
        if _qr_player_id and paid_entry:
            messages.error(request, 'Participation Guarantee requires the player to register and reserve CB from their own signed-in Wallet.' if paid_entry.is_guarantee else 'Paid entry requires the player to register and pay from their own signed-in Wallet.')
            return redirect('tournament_register_melee', tournament_id=tournament.id)
        if _qr_player_id:
            from teams.models import Player as _Player
            try:
                _qr_player = _Player.objects.get(id=_qr_player_id)
            except _Player.DoesNotExist:
                messages.error(request, "QR-scanned player could not be found.")
                return redirect('tournament_register_melee', tournament_id=tournament.id)

            # Duplicate check (also enforced at resolve time, but re-check on POST)
            if MeleePlayer.objects.filter(tournament=tournament, player=_qr_player).exists():
                messages.info(request, f"{_qr_player.name} is already registered for this tournament.")
                return redirect('tournament_register_melee', tournament_id=tournament.id)

            try:
                _, created, _ = register_melee_player_for_tournament(
                    tournament=tournament,
                    player=_qr_player,
                    voucher_code=voucher_code,
                )
            except TournamentRegistrationEligibilityError as exc:
                messages.error(request, ' '.join(exc.messages))
                return redirect('tournament_register_melee', tournament_id=tournament.id)
            if not created:
                messages.info(request, f"{_qr_player.name} is already registered for this tournament.")
                return redirect('tournament_register_melee', tournament_id=tournament.id)
            messages.success(
                request,
                f"{_qr_player.name} has been registered for {tournament.name} via QR scan."
            )
            return redirect('tournament_register_melee', tournament_id=tournament.id)

        # ── Normal branch: register the session player ───────────────────────────
        if not session_player:
            messages.error(request, "Please log in with your PFC identity before registering.")
            return redirect('tournament_register_melee', tournament_id=tournament.id)

        if already_registered:
            messages.info(request, "You are already registered for this tournament.")
            return redirect('tournament_detail', tournament_id=tournament.id)

        # Register through the centralized capacity and voucher service.
        try:
            _, created, _ = register_melee_player_for_tournament(
                tournament=tournament,
                player=session_player,
                voucher_code=voucher_code,
                entry_actor_id=session_player.pk,
                confirmed_entry_units=(int(request.POST['confirmed_entry_units'])
                    if paid_entry and request.POST.get('confirmed_entry_units') == str(paid_entry.fee_units)
                    else None),
            )
        except TournamentRegistrationEligibilityError as exc:
            messages.error(request, ' '.join(exc.messages))
            return redirect('tournament_register_melee', tournament_id=tournament.id)
        if not created:
            messages.info(request, "You are already registered for this tournament.")
            return redirect('tournament_detail', tournament_id=tournament.id)
        if tournament.melee_format == 'tete_a_tete':
            _reg_msg = (
                f"You are registered for {tournament.name}! "
                f"You will play as an individual — no team assignment needed."
            )
        else:
            _reg_msg = (
                f"You are registered for {tournament.name}! "
                f"You will be assigned to a team when registration closes."
            )
        messages.success(request, _reg_msg)
        return redirect('tournament_detail', tournament_id=tournament.id)

    from cert_ratings.peta_keep_all import keep_all_state
    keep_all = keep_all_state(tournament, session_player) if session_player and already_registered else None

    # ── Build context for GET ───────────────────────────────────────────────────
    current_registrations = tournament.melee_players.all().select_related('player')
    # Determine team size from the actual melee_format so tete_a_tete (1v1)
    # is not incorrectly shown as doublets (2) or triplets (3).
    _fmt = tournament.melee_format
    if _fmt == 'tete_a_tete':
        team_size = 1
    elif _fmt == 'doublets':
        team_size = 2
    else:  # triplets or unknown
        team_size = 3
    reg_count = current_registrations.count()
    estimated_teams = reg_count // team_size

    is_full = False
    if tournament.max_participants:
        is_full = reg_count >= tournament.max_participants

    context = {
        'tournament': tournament,
        'session_player': session_player,
        'paid_entry': paid_entry,
        'already_registered': already_registered,
        'current_registrations': current_registrations,
        'registration_count': reg_count,
        'max_participants': tournament.max_participants,
        'is_full': is_full,
        'team_size': team_size,
        'is_singles': _fmt == 'tete_a_tete',
        'estimated_teams': estimated_teams,
        'leftover_players': reg_count % team_size,
        'peta_keep_all': keep_all,
    }

    return render(request, 'tournaments/melee_register.html', context)

def tournament_melee_status(request, tournament_id):
    """View to show Mêlée tournament registration status and generated teams"""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    if not tournament.is_melee:
        messages.error(request, "This tournament is not configured for Mêlée mode.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    # Get registrations and teams
    registrations = tournament.melee_players.all().select_related('player', 'assigned_team')
    generated_teams = []
    
    if tournament.melee_teams_generated:
        # Group registrations by assigned team
        teams_dict = {}
        for reg in registrations:
            if reg.assigned_team:
                if reg.assigned_team.id not in teams_dict:
                    teams_dict[reg.assigned_team.id] = {
                        'team': reg.assigned_team,
                        'players': []
                    }
                teams_dict[reg.assigned_team.id]['players'].append(reg.player)
        
        generated_teams = list(teams_dict.values())
    
    context = {
        'tournament': tournament,
        'registrations': registrations,
        'registration_count': len(registrations),
        'generated_teams': generated_teams,
        'teams_generated': tournament.melee_teams_generated,
    }
    
    return render(request, 'tournaments/melee_status.html', context)



def tournament_generate_melee_teams(request, tournament_id):
    """Admin view to generate Mêlée teams with algorithm selection"""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    # Check admin permissions
    if not request.user.is_staff:
        messages.error(request, "You don't have permission to perform this action.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    # Check if tournament is in Mêlée mode
    if not tournament.is_melee:
        messages.error(request, "This tournament is not configured for Mêlée mode.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    # Check if teams have already been generated
    if tournament.melee_teams_generated:
        messages.warning(request, "Teams have already been generated for this tournament.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    if request.method == 'POST':
        algorithm = request.POST.get('algorithm', 'random')
        
        try:
            teams_created = tournament.generate_melee_teams(algorithm)
            
            if teams_created > 0:
                algorithm_names = {
                    'random': 'Random Assignment',
                    'balanced': 'Balanced by Skill',
                    'snake_draft': 'Snake Draft'
                }
                algorithm_name = algorithm_names.get(algorithm, algorithm)
                
                messages.success(
                    request, 
                    f"Successfully generated {teams_created} teams using {algorithm_name} algorithm!"
                )
            else:
                messages.warning(request, "No teams were generated. Check if there are enough registered players.")
                
        except Exception as e:
            messages.error(request, f"Error generating teams: {e}")
        
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    # Get current registrations for display
    registrations = tournament.melee_players.all().select_related('player')
    # Determine team size from the actual melee_format so tete_a_tete (1v1)
    # is not incorrectly shown as doublets (2) or triplets (3).
    _fmt = tournament.melee_format
    if _fmt == 'tete_a_tete':
        team_size = 1
    elif _fmt == 'doublets':
        team_size = 2
    else:  # triplets or unknown
        team_size = 3
    estimated_teams = len(registrations) // team_size
    
    context = {
        'tournament': tournament,
        'registrations': registrations,
        'registration_count': len(registrations),
        'team_size': team_size,
        'is_singles': _fmt == 'tete_a_tete',
        'estimated_teams': estimated_teams,
        'leftover_players': len(registrations) % team_size,
    }
    
    return render(request, 'tournaments/generate_melee_teams.html', context)


@user_passes_test(is_staff)
def tournament_restore_melee_players(request, tournament_id):
    """Admin view to restore mêlée players to their original teams"""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    # Check if tournament is in Mêlée mode
    if not tournament.is_melee:
        messages.error(request, "This tournament is not configured for Mêlée mode.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    if request.method == 'POST':
        # Perform the restoration
        restored_count = tournament.restore_melee_players_to_original_teams()
        
        if restored_count > 0:
            messages.success(request, f'Successfully restored {restored_count} players to their original teams.')
        else:
            messages.info(request, 'No players needed to be restored (they may already be in their original teams).')
        
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    # GET request: only legacy-transferred records can require restoration.
    # P4 assignment-based tournaments retain Player.team and show an empty
    # confirmation list rather than implying a restoration action is needed.
    melee_players = tournament.melee_players.all()
    players_to_restore = []
    if tournament.melee_roster_mode == tournament.MELEE_ROSTER_MODE_LEGACY:
        from tournaments.melee_lifecycle import temporary_team_ids
        legacy_temp_ids = temporary_team_ids(tournament)
        for mp in melee_players.select_related('player__team', 'original_team'):
            if mp.original_team and mp.player.team_id in legacy_temp_ids:
                players_to_restore.append({
                    'player': mp.player,
                    'current_team': mp.player.team,
                    'original_team': mp.original_team
                })
    
    context = {
        'tournament': tournament,
        'players_to_restore': players_to_restore,
        'total_players': len(players_to_restore),
        'is_complete': tournament.is_tournament_complete(),
    }
    
    return render(request, 'tournaments/restore_melee_players.html', context)

@user_passes_test(is_staff)
def tournament_check_completion(request, tournament_id):
    """Admin view to check tournament completion status and auto-restore if complete"""
    tournament = get_object_or_404(Tournament, id=tournament_id)
    
    if not tournament.is_melee:
        messages.error(request, "This tournament is not configured for Mêlée mode.")
        return redirect('tournament_detail', tournament_id=tournament.id)
    
    is_complete = tournament.is_tournament_complete()
    
    if is_complete:
        # Auto-restore players
        restored_count = tournament.auto_restore_players_on_completion()
        if restored_count > 0:
            messages.success(request, f'Tournament is complete! Auto-restored {restored_count} players to their original teams.')
        else:
            messages.info(request, 'Tournament is complete! All players are already in their original teams.')
    else:
        from matches.models import Match
        pending_matches = Match.objects.filter(
            tournament=tournament,
            status__in=['pending', 'pending_verification', 'active', 'waiting_validation']
        ).count()
        messages.info(request, f'Tournament is not yet complete. {pending_matches} matches are still pending.')
    
    return redirect('tournament_detail', tournament_id=tournament.id)

# Import mêlée leaderboard view
from .melee_leaderboard_view import melee_player_leaderboard as melee_leaderboard


def tournament_melee_qr_resolve(request, tournament_id):
    """
    POST /tournaments/<id>/register/melee/qr-resolve/

    Body (JSON): { "token": "PFC-QR:<OPAQUE_ID>:<HMAC>" }

    Verifies the HMAC token, looks up the player server-side, stores the
    player_id in session['qr_resolved_melee_player_id'] (never the codename),
    and returns safe identity fields for the confirmation modal.

    The session key is consumed (pop-ped) by tournament_register_melee on POST.
    Scope: melee registration only.
    """
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'Method not allowed'}, status=405)

    tournament = get_object_or_404(Tournament, id=tournament_id)

    from community.entry_services import entry_plan
    plan = entry_plan(tournament)
    if plan:
        return JsonResponse({'ok': False, 'error': 'Participation Guarantee requires the player to use their own signed-in Wallet.' if plan.is_guarantee else 'Paid entry requires the player to use their own signed-in Wallet.'}, status=403)

    # Guard: must still be accepting registrations
    if not tournament.is_melee or not tournament.is_active or tournament.melee_teams_generated:
        return JsonResponse({'ok': False, 'error': 'Registration is closed for this tournament.'}, status=403)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)

    token = data.get('token', '').strip()
    if not token:
        return JsonResponse({'ok': False, 'error': 'No token provided'}, status=400)

    from pfc_core.qr_utils import verify_player_token
    player_id = verify_player_token(token)
    if not player_id:
        return JsonResponse({'ok': False, 'error': 'Invalid or tampered QR code'}, status=400)

    from friendly_games.models import PlayerCodename
    try:
        pc = PlayerCodename.objects.select_related('player__team').get(player_id=player_id)
    except PlayerCodename.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Player not found'}, status=404)

    # Check if already registered — return a clear error so the modal can show it
    from .models import MeleePlayer
    if MeleePlayer.objects.filter(tournament=tournament, player=pc.player).exists():
        return JsonResponse({'ok': False, 'error': f'{pc.player.name} is already registered for this tournament.'}, status=409)

    # Store player_id server-side only — codename is never sent to the browser
    request.session['qr_resolved_melee_player_id'] = pc.player.id
    request.session.modified = True

    avatar_url = ''
    try:
        profile = pc.player.profile
        if profile.profile_picture:
            from teams.avatar_utils import profile_avatar_url
            avatar_url = profile_avatar_url(profile, 192)
    except Exception:
        pass

    return JsonResponse({
        'ok': True,
        'player_name': pc.player.name,
        'player_id': pc.player.id,
        'team_name': pc.player.team.name if pc.player.team else '',
        'profile_picture_url': avatar_url,
    })


# ---------------------------------------------------------------------------
# VS Mode views
# ---------------------------------------------------------------------------

def _get_team_from_pin(request, tournament, encounter=None):
    """Resolve an authorized VS side from existing PFC login or scoped QR.

    Normal Google/email player login stores an active player codename, *not*
    a Team-PIN session. Respect that identity before the older Team-PIN
    compatibility formats. A verified QR card may grant browser-scoped,
    encounter-only delegated lineup access for a bounded time. All identities
    are resolved again against current Player.team membership on each request;
    neither client team_id nor a query argument grants permissions.
    """
    from django.utils import timezone
    from teams.models import Team as _Team, Player
    from friendly_games.models import PlayerCodename
    from pfc_core.session_utils import CodenameSessionManager, TeamPinSessionManager
    from pfc_core.team_session_utils import TeamSessionManager

    permitted_ids = (
        {encounter.team1_id, encounter.team2_id} if encounter is not None else None
    )

    def _eligible(team):
        return bool(
            team and not team.is_archived and not team.is_tournament_temp
            and (permitted_ids is None or team.pk in permitted_ids)
        )

    if encounter is not None:
        delegation = request.session.get("vs_lineup_qr_access")
        if isinstance(delegation, dict):
            try:
                valid = (
                    int(delegation.get("encounter_id")) == encounter.pk
                    and 0 <= timezone.now().timestamp() - int(delegation.get("issued_at")) <= 21600
                )
            except (TypeError, ValueError):
                valid = False
            if valid:
                player = Player.objects.select_related("team").filter(
                    pk=delegation.get("player_id")
                ).first()
                if player and _eligible(player.team):
                    return player.team

    # Current PFC player authentication, including Google / email OTP. Never
    # accept a bare client player_id; require the established active codename.
    codename = CodenameSessionManager.get_logged_in_codename(request)
    if codename:
        identity = PlayerCodename.objects.select_related("player__team").filter(
            codename=codename.upper()
        ).first()
        if identity and _eligible(identity.player.team):
            return identity.player.team

    pin = (
        TeamPinSessionManager.get_logged_in_pin(request)
        or TeamSessionManager.get_team_pin(request)
        or request.session.get(f"team_pin_{tournament.id}")
    )
    if not pin:
        return None
    return _Team.objects.filter(
        pin=str(pin).upper(), is_archived=False, is_tournament_temp=False,
        **({"pk__in": permitted_ids} if permitted_ids is not None else {}),
    ).first()


@require_POST
def vs_lineup_qr_resolve(request, encounter_id):
    """Scan a canonical signed PFC player card; stage scoped confirmation."""
    from django.utils import timezone
    from pfc_core.qr_utils import verify_player_token
    from teams.models import Player
    from .models import VSEncounter

    encounter = get_object_or_404(VSEncounter, pk=encounter_id)
    request.session.pop("vs_lineup_scan_candidate", None)
    request.session.modified = True
    try:
        data = json.loads(request.body.decode("utf-8"))
        token = data.get("token", "") if isinstance(data, dict) else ""
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Μη έγκυρο αίτημα QR."}, status=400)
    player_id = verify_player_token(token)
    if not player_id:
        return JsonResponse({"ok": False, "error": "Μη έγκυρη κάρτα PFC."}, status=403)
    person = Player.objects.select_related("team").filter(pk=player_id).first()
    if not person or person.team_id not in (encounter.team1_id, encounter.team2_id):
        return JsonResponse({
            "ok": False, "error": "Ο παίκτης δεν ανήκει σε ομάδα της αναμέτρησης."
        }, status=403)
    if person.team.is_archived or person.team.is_tournament_temp:
        return JsonResponse({"ok": False, "error": "Η ομάδα δεν είναι ενεργή."}, status=403)
    request.session["vs_lineup_scan_candidate"] = {
        "encounter_id": encounter.pk, "player_id": person.pk,
        "issued_at": int(timezone.now().timestamp()),
    }
    request.session.modified = True
    return JsonResponse({
        "ok": True, "player_name": person.name, "team_name": person.team.name,
    })


@require_POST
def vs_lineup_qr_authorize(request, encounter_id):
    """After explicit QR identity confirmation, enable this encounter only."""
    from django.utils import timezone
    from teams.models import Player
    from .models import VSEncounter

    candidate = request.session.pop("vs_lineup_scan_candidate", None)
    request.session.modified = True
    if not isinstance(candidate, dict) or candidate.get("encounter_id") != encounter_id:
        return JsonResponse({"ok": False, "error": "Σάρωσε πρώτα την κάρτα QR."}, status=403)
    try:
        fresh = 0 <= timezone.now().timestamp() - int(candidate.get("issued_at")) <= 180
    except (TypeError, ValueError):
        fresh = False
    if not fresh:
        return JsonResponse({"ok": False, "error": "Η σάρωση έληξε."}, status=403)
    encounter = get_object_or_404(VSEncounter, pk=encounter_id)
    player = Player.objects.select_related("team").filter(
        pk=candidate.get("player_id")
    ).first()
    if not player or player.team_id not in (encounter.team1_id, encounter.team2_id):
        return JsonResponse({"ok": False, "error": "Ο παίκτης δεν ανήκει στην αναμέτρηση."}, status=403)
    if player.team.is_archived or player.team.is_tournament_temp:
        return JsonResponse({"ok": False, "error": "Η ομάδα δεν είναι ενεργή."}, status=403)
    request.session["vs_lineup_qr_access"] = {
        "encounter_id": encounter.pk, "player_id": player.pk,
        "issued_at": int(timezone.now().timestamp()),
    }
    request.session.modified = True
    return JsonResponse({"ok": True, "team_name": player.team.name})



def _activate_locked_vs_match(match_id):
    """Activate a VS match after both teams have locked equal valid lineups.

    The existing generic activation state is preserved: MatchActivation and
    MatchPlayer records are created, then the established court-assignment and
    match-state notification helpers are used.  This helper is VS-only.
    """
    from django.db import transaction
    from matches.models import MatchActivation, MatchPlayer
    from matches.utils import detect_match_type, validate_match_type
    from matches.lifecycle import (
        MatchLifecycleError,
        activate_verified_match,
        mark_match_verified,
    )
    from tournaments.vs_utils import apply_vs_match_format
    from .models import VSLineup

    with transaction.atomic():
        match = Match.objects.select_for_update(of=("self",)).select_related(
            'tournament', 'team1', 'team2'
        ).get(pk=match_id)
        if match.status != 'pending':
            return False, 'This VS match has already been started.'
        if not (match.vs_lineup_team1_locked and match.vs_lineup_team2_locked):
            return False, 'Both teams must lock a lineup before the match can start.'

        lineup1 = VSLineup.objects.prefetch_related('players').filter(
            match=match, team=match.team1
        ).first()
        lineup2 = VSLineup.objects.prefetch_related('players').filter(
            match=match, team=match.team2
        ).first()
        team1_players = list(lineup1.players.all()) if lineup1 else []
        team2_players = list(lineup2.players.all()) if lineup2 else []
        match_type, count1, count2 = detect_match_type(team1_players, team2_players)
        is_valid, error_message = validate_match_type(
            match_type, count1, count2, match.tournament
        )
        if not is_valid:
            return False, error_message
        try:
            apply_vs_match_format(match, match_type, count1, count2)
        except ValueError as exc:
            return False, str(exc)

        match.match_type = match_type
        match.team1_player_count = count1
        match.team2_player_count = count2
        match.save(update_fields=[
            'match_type', 'team1_player_count', 'team2_player_count',
            'vs_points_value', 'updated_at',
        ])

        for team, players, is_initiator in (
            (match.team1, team1_players, True),
            (match.team2, team2_players, False),
        ):
            MatchActivation.objects.get_or_create(
                match=match,
                team=team,
                defaults={'pin_used': team.pin or '', 'is_initiator': is_initiator},
            )
            for player in players:
                MatchPlayer.objects.update_or_create(
                    match=match,
                    player=player,
                    defaults={
                        'team': team,
                        'role': 'flex',
                        'match_format': match_type,
                    },
                )
        MatchPlayer.objects.filter(match=match).update(match_format=match_type)

        # A VS match has both locked lineups at this point, which is the same
        # verified state used by the common transactional activation service.
        mark_match_verified(match.id)
        try:
            activation_outcome = activate_verified_match(match.id)
        except MatchLifecycleError as exc:
            return False, str(exc)
        match.refresh_from_db()

    if activation_outcome.activated:
        return True, 'Both lineups are locked. The VS match is active.'
    return True, 'Both lineups are locked. The match is waiting for a court.'


def vs_lineup_submit(request, match_id):
    """
    POST: Submit (and lock) a team's lineup for a VS sub-game.

    Security rules (server-side, not CSS):
      - Only the two teams that own the encounter may submit lineups.
      - A team may only submit their own lineup (identified via session PIN).
      - Once locked, a lineup cannot be changed.
      - Opponent player names are NEVER returned until BOTH lineups are locked.

    GET: Return current lineup state for the requesting team.

    Response JSON:
      {
        "ok": true,
        "own_lineup_locked": bool,
        "opponent_lineup_locked": bool,
        "both_locked": bool,
        "own_players": [...],          # always visible
        "opponent_players": [...],     # ONLY when both_locked == true
        "opponent_status": "str",      # human-readable status text
      }
    """
    from django.views.decorators.http import require_http_methods
    from .models import VSLineup, VSEncounter
    from teams.models import Player

    match = get_object_or_404(Match, id=match_id)

    if not match.vs_encounter_id:
        return JsonResponse({"ok": False, "error": "Not a VS sub-game"}, status=400)

    encounter: VSEncounter = match.vs_encounter
    tournament = match.tournament

    # Identify the requesting team via session PIN
    requesting_team = _get_team_from_pin(request, tournament, encounter)
    if requesting_team is None:
        return JsonResponse({"ok": False, "error": "Team not identified. Please log in with your team PIN."}, status=403)

    # Verify the team belongs to this encounter
    if requesting_team.pk not in (encounter.team1_id, encounter.team2_id):
        return JsonResponse({"ok": False, "error": "Your team is not part of this encounter."}, status=403)

    is_team1 = (requesting_team.pk == encounter.team1_id)
    opponent_team_id = encounter.team2_id if is_team1 else encounter.team1_id

    activation_message = None
    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, AttributeError):
            return JsonResponse({"ok": False, "error": "Invalid JSON body"}, status=400)

        player_ids = body.get("player_ids", [])
        if not isinstance(player_ids, list):
            return JsonResponse({"ok": False, "error": "player_ids must be a list"}, status=400)
        if len(player_ids) != len(set(player_ids)):
            return JsonResponse({"ok": False, "error": "A player can only be selected once."}, status=400)
        if not 1 <= len(player_ids) <= 3:
            return JsonResponse({
                "ok": False,
                "error": "A VS lineup must contain 1, 2, or 3 players."
            }, status=400)

        # Locking and the opponent-count check share one transaction.  This
        # prevents two simultaneous requests from creating a locked mixed
        # format such as 1v2.
        from django.db import transaction
        with transaction.atomic():
            locked_match = Match.objects.select_for_update().get(pk=match.pk)
            if locked_match.status != 'pending':
                return JsonResponse({
                    "ok": False,
                    "error": "This VS match has already been started."
                }, status=400)

            existing = VSLineup.objects.filter(
                match=locked_match, team=requesting_team
            ).first()
            if existing and existing.is_locked:
                return JsonResponse({
                    "ok": False,
                    "error": "Lineup already locked and cannot be changed."
                }, status=400)

            players = list(Player.objects.filter(
                id__in=player_ids, team=requesting_team
            ))
            if len(players) != len(player_ids):
                return JsonResponse({
                    "ok": False,
                    "error": "One or more player IDs are invalid or do not belong to your team."
                }, status=400)

            opponent_lineup = VSLineup.objects.prefetch_related('players').filter(
                match=locked_match, team_id=opponent_team_id, is_locked=True
            ).first()
            if opponent_lineup and opponent_lineup.players.count() != len(players):
                return JsonResponse({
                    "ok": False,
                    "error": (
                        "Both VS teams must select the same number of players "
                        "for this match."
                    ),
                }, status=400)

            lineup, _ = VSLineup.objects.get_or_create(
                match=locked_match,
                team=requesting_team,
                defaults={"is_locked": False},
            )
            lineup.players.set(players)
            lineup.is_locked = True
            lineup.save(update_fields=["is_locked"])

            if is_team1:
                locked_match.vs_lineup_team1_locked = True
            else:
                locked_match.vs_lineup_team2_locked = True
            locked_match.save(update_fields=[
                'vs_lineup_team1_locked', 'vs_lineup_team2_locked', 'updated_at'
            ])
            match = locked_match

            # The second captain's lineup freeze and match activation are one
            # transaction under the same Match lock. Failure rolls back the
            # second lineup lock, so a retry can never strand this game.
            if match.vs_lineup_team1_locked and match.vs_lineup_team2_locked:
                activated, activation_message = _activate_locked_vs_match(match.id)
                if not activated:
                    transaction.set_rollback(True)
                    return JsonResponse(
                        {"ok": False, "error": activation_message}, status=400
                    )

        match.refresh_from_db()

    # Build response (GET or after POST)
    match.refresh_from_db(fields=["vs_lineup_team1_locked", "vs_lineup_team2_locked"])
    own_locked = match.vs_lineup_team1_locked if is_team1 else match.vs_lineup_team2_locked
    opp_locked = match.vs_lineup_team2_locked if is_team1 else match.vs_lineup_team1_locked
    both_locked = own_locked and opp_locked

    # Own lineup — always visible
    own_lineup_qs = VSLineup.objects.filter(match=match, team=requesting_team).first()
    own_players = []
    if own_lineup_qs:
        own_players = [
            {"id": p.id, "name": p.name}
            for p in own_lineup_qs.players.all()
        ]

    # Opponent lineup — ONLY revealed when both lineups are locked
    opponent_players = []
    if both_locked:
        opp_lineup_qs = VSLineup.objects.filter(match=match, team_id=opponent_team_id).first()
        if opp_lineup_qs:
            opponent_players = [
                {"id": p.id, "name": p.name}
                for p in opp_lineup_qs.players.all()
            ]
        opponent_status = "Lineup revealed"
    elif opp_locked:
        opponent_status = "Opponent lineup submitted — waiting for yours"
    else:
        opponent_status = "Waiting for opponent lineup"

    if both_locked:
        opponent_status = "Lineup revealed"

    return JsonResponse({
        "ok": True,
        "own_lineup_locked": own_locked,
        "opponent_lineup_locked": opp_locked,
        "both_locked": both_locked,
        "own_players": own_players,
        "opponent_players": opponent_players,   # empty until both locked
        "opponent_status": opponent_status,
        "match_status": match.status,
        "match_type": match.match_type,
        "vs_points_value": match.vs_points_value,
        "activation_message": activation_message,
    })


@ensure_csrf_cookie
def vs_encounter_detail(request, encounter_id):
    """
    Display the VS Encounter overview: all sub-games, current scores, and
    lineup status.  Lineup details are hidden server-side until both teams
    have locked their lineups for each sub-game.
    """
    from .models import VSEncounter, VSLineup

    encounter = get_object_or_404(VSEncounter, id=encounter_id)
    tournament = encounter.tournament
    requesting_team = _get_team_from_pin(request, tournament, encounter)

    # Canonical activation uses MatchActivation, not the legacy VS lock flags.
    # Read both sides in the same query; expose only submission booleans.
    from matches.models import MatchActivation
    activations = MatchActivation.objects.filter(match_id=models.OuterRef("pk"))
    sub_games = Match.objects.filter(vs_encounter=encounter).annotate(
        team1_has_activation=models.Exists(activations.filter(team_id=encounter.team1_id)),
        team2_has_activation=models.Exists(activations.filter(team_id=encounter.team2_id)),
    ).order_by("id")

    # Build sub-game context with lineup visibility rules applied
    sub_game_data = []
    for match in sub_games:
        t1_locked = match.vs_lineup_team1_locked
        t2_locked = match.vs_lineup_team2_locked
        both_locked = t1_locked and t2_locked

        lineup1 = VSLineup.objects.filter(match=match, team=encounter.team1).first()
        lineup2 = VSLineup.objects.filter(match=match, team=encounter.team2).first()

        # Determine what the requesting team can see
        if requesting_team and requesting_team.pk == encounter.team1_id:
            own_lineup = lineup1
            opp_lineup = lineup2 if both_locked else None
            own_locked = t1_locked
            opp_locked = t2_locked
        elif requesting_team and requesting_team.pk == encounter.team2_id:
            own_lineup = lineup2
            opp_lineup = lineup1 if both_locked else None
            own_locked = t2_locked
            opp_locked = t1_locked
        else:
            # Spectator or unknown team — show nothing until both locked
            own_lineup = None
            opp_lineup = None
            own_locked = t1_locked
            opp_locked = t2_locked

        sub_game_data.append({
            "match": match,
            "team1_submitted": match.team1_has_activation or t1_locked,
            "team2_submitted": match.team2_has_activation or t2_locked,
            "both_locked": both_locked,
            "own_locked": own_locked,
            "opp_locked": opp_locked,
            "own_lineup": own_lineup,
            "opp_lineup": opp_lineup,
        })

    from .sheet_attestation import sheet_status
    sheet = sheet_status(encounter)
    context = {
        "encounter": encounter,
        "tournament": tournament,
        "requesting_team": requesting_team,
        "sub_game_data": sub_game_data,
        "team1": encounter.team1,
        "team2": encounter.team2,
        "sheet": sheet,
        "sheet_team1": sheet["records"].get("team1"),
        "sheet_team2": sheet["records"].get("team2"),
        "sheet_referee": sheet["records"].get("referee"),
        "can_set_sheet_referee": bool(
            request.user.is_authenticated and request.user.is_staff
            and sheet["ready"] and not sheet["locked"]
            and not encounter.sheet_attestations.exists()
        ),
    }
    return render(request, "tournaments/vs_encounter_detail.html", context)


@ensure_csrf_cookie
def vs_sub_game_detail(request, match_id):
    """Historical VS URL; the canonical Match lifecycle owns player selection.

    Keep old bookmarks valid without exposing a second writable activation UI.
    The original match_detail -> match_activate flow preserves roles, Court,
    clocks and QR opponent handoff.
    """
    match = get_object_or_404(Match, id=match_id)
    if not match.vs_encounter_id:
        return JsonResponse({"error": "Not a VS sub-game"}, status=400)
    return redirect("match_detail", match_id=match.pk)


# ── Simplified tournament registration AJAX endpoints ─────────────────────────

@require_POST
def tournament_register_api_pin(request, tournament_id):
    """
    POST /tournaments/<id>/register/api/pin/
    Body (JSON): { "pin": "123456" }

    Validates the PIN, checks eligibility, and registers the team.
    Returns team name + players for confirmation, or registers immediately.
    """
    import json as _json
    from django.http import JsonResponse
    from tournaments.subteam_forms import QuickTeamRegistrationForm

    tournament = get_object_or_404(Tournament, id=tournament_id)
    if not tournament.is_active:
        return JsonResponse({"error": "Tournament is not accepting registrations."}, status=400)

    try:
        data = _json.loads(request.body)
    except (_json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    pin = str(data.get("pin", "")).strip()
    if not pin:
        return JsonResponse({"error": "PIN is required."}, status=400)

    form = QuickTeamRegistrationForm(
        tournament,
        {"team_pin": pin},
        allow_existing_registration=True,
    )
    if not form.is_valid():
        errors = []
        for field_errors in form.errors.values():
            errors.extend(field_errors)
        return JsonResponse({"error": " ".join(errors)}, status=400)

    team = form.team
    # Player has no direct position field; return the existing roster identity only.
    players = list(team.players.values("id", "name"))
    # Resolve through the existing Team Sign-in persistence workflow rather
    # than maintaining a parallel TournamentTeam-only registration path.
    from signin.services import activate_team_tournament_signin
    from .registration_services import TournamentRegistrationEligibilityError
    try:
        registration = activate_team_tournament_signin(
            team=team,
            tournament=tournament,
            voucher_code=data.get("voucher_code", ""),
        )
    except TournamentRegistrationEligibilityError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    tournament_team = registration["tournament_team"]

    return JsonResponse({
        "ok": True,
        "team_id":   team.id,
        "team_name": team.name,
        "players":   players,
        "tournament_team_id": tournament_team.id,
    })


@require_POST
def tournament_register_api_my_team(request, tournament_id):
    """
    POST /tournaments/<id>/register/api/my-team/

    Registers the logged-in user's team without exposing the PIN to the client.
    """
    import json as _json
    from django.http import JsonResponse
    from teams.utils import get_team_info_from_session
    from tournaments.subteam_forms import QuickTeamRegistrationForm

    tournament = get_object_or_404(Tournament, id=tournament_id)
    if not tournament.is_active:
        return JsonResponse({"error": "Tournament is not accepting registrations."}, status=400)

    try:
        data = _json.loads(request.body or "{}")
    except (_json.JSONDecodeError, ValueError):
        data = {}

    team_info = get_team_info_from_session(request)
    if not team_info or not team_info.get("team_pin"):
        return JsonResponse({"error": "No team found in your session. Please log in with your team first."}, status=400)

    pin = team_info["team_pin"]
    form = QuickTeamRegistrationForm(
        tournament,
        {"team_pin": pin},
        allow_existing_registration=True,
    )
    if not form.is_valid():
        errors = []
        for field_errors in form.errors.values():
            errors.extend(field_errors)
        return JsonResponse({"error": " ".join(errors)}, status=400)

    team = form.team
    # Player has no direct position field; return the existing roster identity only.
    players = list(team.players.values("id", "name"))
    # Resolve through the existing Team Sign-in persistence workflow rather
    # than maintaining a parallel TournamentTeam-only registration path.
    from signin.services import activate_team_tournament_signin
    from .registration_services import TournamentRegistrationEligibilityError
    try:
        registration = activate_team_tournament_signin(
            team=team,
            tournament=tournament,
            voucher_code=data.get("voucher_code", ""),
        )
    except TournamentRegistrationEligibilityError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    tournament_team = registration["tournament_team"]

    return JsonResponse({
        "ok": True,
        "team_id":   team.id,
        "team_name": team.name,
        "players":   players,
        "tournament_team_id": tournament_team.id,
    })


@require_POST
def tournament_register_api_qr_team(request, tournament_id):
    """
    POST /tournaments/<id>/register/api/qr-team/

    Reads qr_resolved_codename from the server session (placed there by the
    existing QR scan), resolves the player's team, and registers it.
    The PIN is never sent to the client.
    """
    import json as _json
    from django.http import JsonResponse
    from pfc_core.session_utils import CodenameSessionManager
    from teams.models import Team
    from tournaments.subteam_forms import QuickTeamRegistrationForm

    tournament = get_object_or_404(Tournament, id=tournament_id)
    if not tournament.is_active:
        return JsonResponse({"error": "Tournament is not accepting registrations."}, status=400)

    try:
        data = _json.loads(request.body or "{}")
    except (_json.JSONDecodeError, ValueError):
        data = {}

    # Read and pop the codename stored by the QR scan
    codename = request.session.pop("qr_resolved_codename", None)
    if not codename:
        return JsonResponse({"error": "No QR scan found. Please scan a player QR card first."}, status=400)

    # Resolve the player
    from friendly_games.models import PlayerCodename
    try:
        pc = PlayerCodename.objects.select_related("player__team").get(codename=codename)
    except PlayerCodename.DoesNotExist:
        return JsonResponse({"error": "Player not found."}, status=400)

    player = pc.player
    team = getattr(player, "team", None)
    if not team:
        return JsonResponse({"error": f"Player '{player.name}' is not a member of any team."}, status=400)

    if team.is_archived or team.is_tournament_temp:
        return JsonResponse({"error": f"Team '{team.name}' is not eligible for tournament registration."}, status=400)

    form = QuickTeamRegistrationForm(
        tournament,
        {"team_pin": team.pin},
        allow_existing_registration=True,
    )
    if not form.is_valid():
        errors = []
        for field_errors in form.errors.values():
            errors.extend(field_errors)
        return JsonResponse({"error": " ".join(errors)}, status=400)

    # Player has no direct position field; return the existing roster identity only.
    players = list(team.players.values("id", "name"))
    # Resolve through the existing Team Sign-in persistence workflow rather
    # than maintaining a parallel TournamentTeam-only registration path.
    from signin.services import activate_team_tournament_signin
    from .registration_services import TournamentRegistrationEligibilityError
    try:
        registration = activate_team_tournament_signin(
            team=team,
            tournament=tournament,
            voucher_code=data.get("voucher_code", ""),
        )
    except TournamentRegistrationEligibilityError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    tournament_team = registration["tournament_team"]

    return JsonResponse({
        "ok": True,
        "team_id":   team.id,
        "team_name": team.name,
        "scanned_player": player.name,
        "players":   players,
        "tournament_team_id": tournament_team.id,
    })


@require_POST
def tournament_peta_keep_all(request, tournament_id):
    """Only the registered player may select Keep All before roster freeze."""
    from friendly_games.models import PlayerCodename
    from cert_ratings.peta_keep_all import set_keep_all_choice
    from cert_ratings.peta_models import PetaEvent
    from django.http import HttpResponseBadRequest, HttpResponseForbidden
    tournament = get_object_or_404(Tournament, pk=tournament_id)
    codename = request.session.get("player_codename")
    if not codename or not request.session.get("session_active"):
        return HttpResponseForbidden("Sign in with your PFC player identity.")
    try:
        player = PlayerCodename.objects.select_related("player").get(
            codename=codename.upper()
        ).player
    except PlayerCodename.DoesNotExist:
        return HttpResponseForbidden("Invalid player identity.")
    selection = request.POST.get("keep_all")
    if selection not in ("yes", "no"):
        return HttpResponseBadRequest("Invalid Keep All selection.")
    try:
        set_keep_all_choice(tournament.pk, player.pk, selection == "yes")
    except (ValueError, PetaEvent.DoesNotExist) as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Keep All preference saved. It locks when teams are generated.")
    return redirect("tournament_register_melee", tournament_id=tournament.pk)
