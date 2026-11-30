from django.urls import path
from . import views, multi_views

app_name = 'match_tracking'

urlpatterns = [
    path('multi/', multi_views.multi_tracking_page, name='multi_tracking_page'),
    path('multi/authorize/', multi_views.multi_authorize, name='multi_authorize'),
    path('multi/players/', multi_views.multi_players, name='multi_players'),
    # Tournament match tracking page:  /track/match/<match_id>/
    path('<str:match_type>/<int:pk>/', views.tracking_page, name='tracking_page'),
    # Player shot stats API:           /track/match/<match_id>/player/<player_id>/stats/
    path('<str:match_type>/<int:pk>/player/<int:player_id>/stats/', views.player_stats_api, name='player_stats_api'),
    # Participant verification API:    /track/match/<match_id>/verify/
    path('<str:match_type>/<int:pk>/verify/', views.verify_participant, name='verify_participant'),
    # Broadcast consent API:            /track/match/<match_id>/broadcast-permission/
    path('<str:match_type>/<int:pk>/broadcast-permission/', views.broadcast_permission, name='broadcast_permission'),
    # Shot recording API:               /track/match/<match_id>/shot/
    path('<str:match_type>/<int:pk>/shot/', views.record_shot, name='record_shot'),
    # Game status poll:                   /track/match/<match_id>/status/
    path('<str:match_type>/<int:pk>/status/', views.game_status_api, name='game_status_api'),
    # Undo last shot:                      /track/match/<match_id>/undo/
    path('<str:match_type>/<int:pk>/undo/', views.undo_last_shot, name='undo_last_shot'),
    # Export PDF:                           /track/match/<match_id>/pdf/
    path('<str:match_type>/<int:pk>/pdf/', views.export_pdf, name='export_pdf'),
    # End tracking session:                  /track/match/<match_id>/end-session/
    path('<str:match_type>/<int:pk>/end-session/', views.end_tracking_session, name='end_tracking_session'),
]
