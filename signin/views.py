from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from django.views.decorators.http import require_POST
from tournaments.models import Tournament, MeleePlayer
from teams.models import Team
from friendly_games.models import PlayerCodename
from pfc_core.session_utils import CodenameSessionManager
from pfc_core.team_access import establish_team_access_session, request_has_team_access
from .forms import TournamentSigninForm
from .models import TeamTournamentSignin
from .services import activate_team_tournament_signin

def tournament_signin_list(request):
    """View for listing available tournaments for sign-in"""
    q = request.GET.get('q', '').strip()
    qs = Tournament.objects.filter(is_active=True, is_archived=False).order_by('-start_date', '-created_at')
    if q:
        qs = qs.filter(name__icontains=q)

    context = {
        'active_tournaments': qs,
        'search_query': q,
    }
    return render(request, 'signin/tournament_signin_list.html', context)

def tournament_signin(request):
    """View for teams to sign in to tournaments using their PIN, or individual players for Mêlée tournaments"""
    tournament_id = request.GET.get('tournament')
    selected_tournament = None
    
    if tournament_id:
        try:
            selected_tournament = Tournament.objects.get(id=tournament_id)
        except Tournament.DoesNotExist:
            pass
    
    if selected_tournament and selected_tournament.is_melee:
        from community.entry_services import entry_plan
        if entry_plan(selected_tournament):
            return redirect('tournament_register_melee', tournament_id=selected_tournament.id)

    # Handle Mêlée tournament registration
    if selected_tournament and selected_tournament.is_melee:
        if request.method == 'POST':
            codename = request.POST.get('codename', '').strip()
            
            if not codename:
                messages.error(request, "Please enter your codename.")
                return render(request, 'signin/tournament_signin.html', {
                    'selected_tournament': selected_tournament,
                    'is_melee': True
                })
            
            # Check if tournament has already started
            now = timezone.now()
            if now > selected_tournament.start_date:
                messages.error(
                    request, 
                    f"Oooops! Tournament {selected_tournament.name} has already started. "
                    f"Try begging the admin, see if it helps."
                )
                return redirect('tournament_signin_list')
            
            # Check if teams have already been generated
            if selected_tournament.melee_teams_generated:
                messages.error(
                    request, 
                    f"Registration is closed. Teams have already been generated for {selected_tournament.name}."
                )
                return render(request, 'signin/tournament_signin.html', {
                    'selected_tournament': selected_tournament,
                    'is_melee': True
                })
            
            try:
                # Get or create player codename
                player_codename = PlayerCodename.objects.get(codename=codename)
                
                from tournaments.registration_services import (
                    TournamentRegistrationEligibilityError,
                    register_melee_player_for_tournament,
                )
                try:
                    _, created, _ = register_melee_player_for_tournament(
                        tournament=selected_tournament,
                        player=player_codename.player,
                        voucher_code=request.POST.get('voucher_code', ''),
                    )
                except TournamentRegistrationEligibilityError as exc:
                    messages.error(request, ' '.join(exc.messages))
                else:
                    if created:
                        messages.success(request, f"Successfully registered for {selected_tournament.name} Mêlée tournament!")
                    else:
                        messages.info(request, f"You are already registered for {selected_tournament.name}.")
                
                # Get logged-in codename for auto-fill
                logged_in_codename = CodenameSessionManager.get_logged_in_codename(request) if CodenameSessionManager.is_logged_in(request) else ''
                
                return render(request, 'signin/tournament_signin.html', {
                    'selected_tournament': selected_tournament,
                    'is_melee': True,
                    'registered_players': MeleePlayer.objects.filter(tournament=selected_tournament),
                    'logged_in_codename': logged_in_codename  # Add for auto-fill
                })
                
            except PlayerCodename.DoesNotExist:
                messages.error(request, f"Codename '{codename}' not found. Please check your codename.")
                # Get logged-in codename for auto-fill
                logged_in_codename = CodenameSessionManager.get_logged_in_codename(request) if CodenameSessionManager.is_logged_in(request) else ''
                
                return render(request, 'signin/tournament_signin.html', {
                    'selected_tournament': selected_tournament,
                    'is_melee': True,
                    'logged_in_codename': logged_in_codename  # Add for auto-fill
                })
        
        else:
            # GET request for Mêlée tournament
            # Get logged-in codename for auto-fill
            logged_in_codename = CodenameSessionManager.get_logged_in_codename(request) if CodenameSessionManager.is_logged_in(request) else ''
            
            return render(request, 'signin/tournament_signin.html', {
                'selected_tournament': selected_tournament,
                'is_melee': True,
                'registered_players': MeleePlayer.objects.filter(tournament=selected_tournament),
                'logged_in_codename': logged_in_codename  # Add for auto-fill
            })
    
    # Handle regular team tournament sign-in
    if request.method == 'POST':
        form = TournamentSigninForm(request.POST)
        if form.is_valid():
            team = form.cleaned_data['team']
            tournament = form.cleaned_data['tournament']
            
            # Check if tournament has already started
            now = timezone.now()
            if now > tournament.start_date:
                messages.error(
                    request, 
                    f"Oooops! Tournament {tournament.name} has already started. "
                    f"Try begging the admin, see if it helps."
                )
                return redirect('tournament_signin_list')
            
            # Check if already signed in
            if hasattr(form, 'signin_exists') and form.signin_exists:
                messages.info(request, f"Your team is already signed in to {tournament.name}.")
            else:
                # Persist through the shared Team Sign-in workflow. This keeps
                # the active TeamTournamentSignin and TournamentTeam records in
                # sync, exactly as the legacy form has always required.
                from tournaments.registration_services import TournamentRegistrationEligibilityError
                try:
                    activate_team_tournament_signin(
                        team=team,
                        tournament=tournament,
                        voucher_code=form.cleaned_data.get('voucher_code', ''),
                    )
                except TournamentRegistrationEligibilityError as exc:
                    messages.error(request, ' '.join(exc.messages))
                    return render(request, 'signin/tournament_signin.html', {
                        'form': form,
                        'selected_tournament': tournament,
                        'is_melee': False,
                    })
                messages.success(request, f"Successfully signed in to {tournament.name}.")
            
            # A successful Team PIN sign-in is the existing authoritative
            # proof required for the subsequent dashboard and sign-out actions.
            establish_team_access_session(request, team)
            return redirect('team_tournament_dashboard', team_id=team.id, tournament_id=tournament.id)
    else:
        form = TournamentSigninForm()
        if selected_tournament:
            form.fields['tournament'].initial = selected_tournament.id
    
    # Get logged-in codename for auto-fill
    logged_in_codename = CodenameSessionManager.get_logged_in_codename(request) if CodenameSessionManager.is_logged_in(request) else ''

    # Get team info for the "Register My Team" quick button
    from teams.utils import get_team_info_from_session
    team_info = get_team_info_from_session(request)

    context = {
        'form': form,
        'selected_tournament': selected_tournament,
        'logged_in_codename': logged_in_codename,
        'is_melee': selected_tournament.is_melee if selected_tournament else False,
        'team_info': team_info,
    }
    return render(request, 'signin/tournament_signin.html', context)

def team_tournament_dashboard(request, team_id, tournament_id):
    """Dashboard view for an authorised team signed in to a tournament."""
    team = get_object_or_404(Team, id=team_id)
    tournament = get_object_or_404(Tournament, id=tournament_id)
    if not request_has_team_access(request, team):
        raise PermissionDenied("You are not authorised to view this team dashboard.")

    # Verify team is signed in to this tournament
    signin = get_object_or_404(TeamTournamentSignin, team=team, tournament=tournament, is_active=True)
    
    context = {
        'team': team,
        'tournament': tournament,
        'signin': signin,
    }
    return render(request, 'signin/team_tournament_dashboard.html', context)

@require_POST
def tournament_signout(request, team_id, tournament_id):
    """Sign an authorised team out of a tournament."""
    team = get_object_or_404(Team, id=team_id)
    tournament = get_object_or_404(Tournament, id=tournament_id)
    if not request_has_team_access(request, team):
        raise PermissionDenied("You are not authorised to sign this team out.")

    # Find and deactivate sign-in record
    signin = get_object_or_404(TeamTournamentSignin, team=team, tournament=tournament, is_active=True)
    signin.is_active = False
    signin.save()
    
    messages.success(request, f"Successfully signed out from {tournament.name}.")
    return redirect('tournament_signin_list')
