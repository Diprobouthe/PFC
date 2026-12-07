from django.urls import path, include
from . import views
from community import checkin_views

from cert_ratings.peta_audit_pdf import peta_audit_pdf

urlpatterns = [
    path('checkin/pending/', checkin_views.pending, name='tournament_checkin_pending'),
    path('<int:tournament_id>/checkin/request/', checkin_views.open_checkin, name='tournament_checkin_open'),
    path('<int:tournament_id>/checkin/manage/', checkin_views.manage, name='tournament_checkin_manage'),
    path('<int:tournament_id>/checkin/', checkin_views.player_checkin, name='tournament_checkin_player'),
    path('<int:tournament_id>/peta/audit/pdf/', peta_audit_pdf, name='peta_audit_pdf'),
    path('', views.tournament_list, name='tournament_list'),
    path('<int:tournament_id>/', views.tournament_detail, name='tournament_detail'),
    path('<int:tournament_id>/overview/', views.tournament_overview, name='tournament_overview'),
    path('<int:tournament_id>/overview/cards/', views.tournament_overview_cards, name='tournament_overview_cards'),
    path('create/', views.tournament_create, name='tournament_create'),
    path('<int:tournament_id>/update/', views.tournament_update, name='tournament_update'),
    path('<int:tournament_id>/report/pdf/', views.tournament_report_pdf, name='tournament_report_pdf'),
    path('<int:tournament_id>/report/notes/', views.update_tournament_report_notes, name='update_tournament_report_notes'),
    path('vs/encounter/<int:encounter_id>/sheet/qr-resolve/', views.vs_sheet_qr_resolve, name='vs_sheet_qr_resolve'),
    path('vs/encounter/<int:encounter_id>/sheet/attest/', views.vs_sheet_attest, name='vs_sheet_attest'),
    path('vs/encounter/<int:encounter_id>/sheet/referee/', views.vs_sheet_referee_setting, name='vs_sheet_referee_setting'),
    path('<int:tournament_id>/assign_teams/', views.tournament_assign_teams, name='tournament_assign_teams'),
    path('<int:tournament_id>/archive/', views.tournament_archive, name='tournament_archive'),
    path('<int:tournament_id>/generate_matches/', views.generate_matches, name='generate_matches'),
    path('<int:tournament_id>/register/', views.tournament_register, name='tournament_register'),
    path('<int:tournament_id>/register/choice/', views.tournament_register_choice, name='tournament_register_choice'),
    path('<int:tournament_id>/register/subteams/', views.tournament_register_subteams, name='tournament_register_subteams'),
    
    # Mêlée Mode URLs
    path('<int:tournament_id>/register/melee/', views.tournament_register_melee, name='tournament_register_melee'),
    path('<int:tournament_id>/peta/keep-all/', views.tournament_peta_keep_all, name='tournament_peta_keep_all'),
    path('<int:tournament_id>/register/melee/qr-resolve/', views.tournament_melee_qr_resolve, name='tournament_melee_qr_resolve'),
    path('<int:tournament_id>/melee/status/', views.tournament_melee_status, name='tournament_melee_status'),
    path('<int:tournament_id>/melee/generate/', views.tournament_generate_melee_teams, name='tournament_generate_melee_teams'),
    path('<int:tournament_id>/melee/restore/', views.tournament_restore_melee_players, name='tournament_restore_melee_players'),
    path('<int:tournament_id>/melee/check_completion/', views.tournament_check_completion, name='tournament_check_completion'),
    path('<int:tournament_id>/melee/leaderboard/', views.melee_leaderboard, name='melee_leaderboard'),
    
    # Simplified registration AJAX endpoints
    path('<int:tournament_id>/register/api/pin/', views.tournament_register_api_pin, name='tournament_register_api_pin'),
    path('<int:tournament_id>/register/api/my-team/', views.tournament_register_api_my_team, name='tournament_register_api_my_team'),
    path('<int:tournament_id>/register/api/qr-team/', views.tournament_register_api_qr_team, name='tournament_register_api_qr_team'),

    # Include monitoring URLs
    path('', include('tournaments.urls_monitoring')),

    # VS Mode URLs
    path('vs/encounter/<int:encounter_id>/', views.vs_encounter_detail, name='vs_encounter_detail'),
    path('vs/sub-game/<int:match_id>/', views.vs_sub_game_detail, name='vs_sub_game_detail'),
    path('vs/lineup/<int:match_id>/submit/', views.vs_lineup_submit, name='vs_lineup_submit'),
    path('vs/encounter/<int:encounter_id>/lineup/qr-resolve/', views.vs_lineup_qr_resolve, name='vs_lineup_qr_resolve'),
    path('vs/encounter/<int:encounter_id>/lineup/qr-authorize/', views.vs_lineup_qr_authorize, name='vs_lineup_qr_authorize'),
]
