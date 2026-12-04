from django.urls import path
from . import views
from . import api_views
from . import coach_report_http

urlpatterns = [
    path('', views.team_list, name='team_list'),
    path('create/', views.team_create, name='team_create'),
    path('<int:team_id>/', views.team_detail, name='team_detail'),
    path('login/', views.team_login, name='team_login'),
    path('matches/', views.team_matches, name='team_matches'),
    path('submit-score/', views.team_submit_score, name='team_submit_score'),
    path('players/leaderboard/', views.player_leaderboard, name='player_leaderboard'),
    path('players/friendly-leaderboard/', views.friendly_games_leaderboard, name='friendly_games_leaderboard'),
    path('players/pfc-market/', views.pfc_market, name='pfc_market'),
    path('players/<int:player_id>/tournament-history/<int:tournament_id>/', views.player_tournament_history_detail, name='player_tournament_history_detail'),
    path('players/<int:player_id>/match-history/', views.player_match_history_page, name='player_match_history_page'),
    path('players/<int:player_id>/', views.player_profile, name='player_profile'),
    path('players/<int:player_id>/ai-coach-report/', coach_report_http.ai_coach_report, name='ai_coach_report'),
    path('players/<int:player_id>/qr-card/', views.player_qr_card, name='player_qr_card'),
    path('players/create/', views.public_player_create, name='public_player_create'),
    path('players/edit/', views.edit_player_profile, name='edit_player_profile'),
    path('players/login/', views.player_login, name='player_login'),
    path('api/search/', views.team_search_api, name='team_search_api'),
    path('api/player-search/', views.player_search_api, name='player_search_api'),
    path('api/player-lookup/', api_views.player_lookup_api, name='player_lookup_api'),
    path('<int:team_id>/pin/', views.show_team_pin, name='show_team_pin'),
]
