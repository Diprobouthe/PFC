from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.views.static import serve
from . import views
from . import auth_views
from . import simple_creator
from . import my_matches_view
from . import smart_router, smart_discovery
from . import pwa_views
from . import public_docs

# Keep the standard AdminSite, authentication, routes and registered ModelAdmins.
admin.site.site_header = "PFC Control Center"
admin.site.site_title = "PFC Admin"
admin.site.index_title = "Control Center"
admin.site.index_template = "admin/pfc_control_center.html"

urlpatterns = [
    # Standard Django language-cookie endpoint. Existing PFC URLs remain
    # unchanged; no language-prefixed routes are introduced.
    path('i18n/', include('django.conf.urls.i18n')),
    # Optional PWA install assets. These root-level URLs give the service worker
    # scope over existing deep links without changing any application route.
    path('manifest.webmanifest', pwa_views.web_app_manifest, name='pwa_manifest'),
    path('service-worker.js', pwa_views.service_worker, name='pwa_service_worker'),
    # Public multilingual documentation, independent of application language cookies.
    path('docs/', public_docs.docs_root, name='pfc_public_docs_root'),
    path('docs/<str:lang>/', public_docs.documentation, name='pfc_public_docs'),
    path('docs/<str:lang>/<slug:topic>/', public_docs.documentation, name='pfc_public_docs_topic'),
    path('sitemap.xml', public_docs.sitemap, name='pfc_public_sitemap'),
    path('robots.txt', public_docs.robots, name='pfc_public_robots'),
    path('llms.txt', public_docs.llms, name='pfc_public_llms'),
    path('llms-full.txt', public_docs.llms_full, name='pfc_public_llms_full'),
    path('', views.home, name='home'),
    path('api/home-weather/', views.home_weather, name='home_weather'),
    path('api/home-presence-candidates/', views.home_presence_candidates, name='home_presence_candidates'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('my-matches/', smart_router.resolve_decision_url, name='my_active_matches'),
    path('my-matches/preferences/', smart_discovery.save_preferences, name='smart_save_preferences'),
    path('my-matches/impressions/', smart_discovery.record_impressions, name='smart_record_impressions'),
    path('my-matches/discovery/', smart_discovery.discovery_search, name='smart_discovery_search'),
    path('my-matches/next-url/', smart_router.resolve_next_url, name='pfc_next_url'),
    path('my-matches/qr-next-action/', smart_router.resolve_scanned_player_next_url, name='pfc_qr_next_action'),
    path('my-matches/list/', smart_router.my_matches_list, name='my_matches_list'),
    path('my-matches/old/', my_matches_view.my_active_matches, name='my_active_matches_old'),
    path('admin/', admin.site.urls),
    path('tournaments/', include('tournaments.urls')),
    path('matches/', include('matches.urls')),
    path('teams/', include('teams.urls')),
    path('leaderboards/', include('leaderboards.urls')),
    path('courts/', include('courts.urls')),
    path('signin/', include('signin.urls')),
    path('friendly-games/', include('friendly_games.urls')),  # New parallel friendly games system
    path('billboard/', include('billboard.urls')),  # Billboard module for player activity declarations
    path('invites/', include('invites.urls')),  # Targeted invitation system
    path('community/', include('community.urls')),

    # Shot Accuracy Tracker API
    path('api/shoot/', include('shooting.urls')),
    path('api/', include('pfc_events.urls')),

    # Shooting Practice Module (v0.1)
    path('practice/', include('practice.urls')),

    # Match Tracking (new, isolated — no changes to existing apps)
    path('track/', include('match_tracking.urls', namespace='match_tracking')),

    # Certifying Entity ratings
    path('cert/', include('cert_ratings.urls', namespace='cert_ratings')),

    # Simple Tournament Creator
    path('simple/', simple_creator.simple_creator_home, name='simple_creator_home'),
    path('simple/venues/', simple_creator.simple_creator_venue_search, name='simple_creator_venue_search'),
    path('simple/create/', simple_creator.create_simple_tournament, name='create_simple_tournament'),
    path('simple/success/', simple_creator.simple_creator_success, name='simple_creator_success'),
    path('simple/manage/<int:tournament_id>/', simple_creator.manage_tournament, name='manage_tournament'),
    path('simple/manage/<int:tournament_id>/players/<int:melee_player_id>/remove/', simple_creator.remove_simple_tournament_player, name='remove_simple_tournament_player'),
    path('simple/start/<int:tournament_id>/', simple_creator.start_tournament, name='start_tournament'),
    path('simple/courts/', simple_creator.get_available_courts, name='get_available_courts'),
    path('simple/validate-voucher/', simple_creator.validate_voucher, name='validate_voucher'),
    path('simple/cleanup/<int:tournament_id>/', simple_creator.cleanup_empty_mele_teams, name='cleanup_empty_mele_teams'),

    # Authentication URLs
    path('player-auth/', include('player_auth.urls')),  # New: Google + Email OTP auth
    path('auth/login/', auth_views.codename_login, name='codename_login'),
    path('auth/logout/', auth_views.codename_logout, name='codename_logout'),
    path('auth/status/', auth_views.codename_status, name='codename_status'),
    path('auth/modal/', auth_views.quick_login_modal, name='quick_login_modal'),

    # Team PIN Authentication URLs
    path('auth/team/login/', auth_views.team_pin_login, name='team_pin_login'),
    path('auth/team/logout/', auth_views.team_pin_logout, name='team_pin_logout'),
    path('auth/team/status/', auth_views.team_pin_status, name='team_pin_status'),
    path('auth/team/modal/', auth_views.team_login_modal, name='team_login_modal'),
    path('auth/team/check/', views.check_team_session, name='check_team_session'),
]

# ---------------------------------------------------------------------------
# Permanent explicit media-serving route.
# Uses django.views.static.serve directly so media files (player images,
# team logos, court photos, etc.) are always accessible regardless of the
# DEBUG setting or deployment environment (including Render production).
#
# IMPORTANT: Do NOT replace this with the static(...) helper — that helper
# is development-only and will not serve files when DEBUG=False.
# This re_path must remain in all future URL configurations.
# ---------------------------------------------------------------------------
urlpatterns += [
    re_path(r"^media/(?P<path>.*)$", serve, {
        "document_root": settings.MEDIA_ROOT,
    }),
]
