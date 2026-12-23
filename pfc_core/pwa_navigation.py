"""Navigation-only PWA policy; never changes an action or grants access."""
from django.utils import timezone

# Fail closed on new routes: dedicated game, registration, QR, live practice and
# checkout screens keep their own controls. Only audited browsing pages opt in.
PWA_NAV_SECTIONS = {
    "home": "home",
    "practice:practice_home": "practice",
    "practice:session_history": "practice",
    "invites:hub": "messages",
    "billboard:list": "courts",
    "nearby_courts": "courts",
    "court_list": "courts",
    "court_detail": "courts",
    "court_complex_list": "courts",
    "court_complex_detail": "courts",
    "my_matches_list": "matches",
    "match_list": "matches",
    "tournament_matches": "matches",
    "match_history_page": "matches",
    "live_scores_list": "matches",
    "tournament_list": "matches",
    "team_list": "teams",
    "team_detail": "teams",
    "player_leaderboard": "teams",
    "friendly_games_leaderboard": "teams",
    "pfc_market": "teams",
    "player_profile": "teams",
    "community:wallet": "wallet",
    "community:market": "wallet",
    "community:nearby_businesses": "business",
    "community:business_directory": "business",
    "community:business_detail": "business",
    "community:market_orders": "wallet",
    "community:discount_privileges": "wallet",
    "community:collective_list": "wallet",
}


def navigation_context(request, player):
    match = getattr(request, "resolver_match", None)
    section = PWA_NAV_SECTIONS.get(match.view_name if match else None)
    if not section:
        return {}
    # Task and purchase builders are dedicated actions, not the Messages hub.
    if section == "messages" and (request.GET.get("task") or request.GET.get("purchase")):
        return {}
    # Reuse the wallet endpoint's eligibility policy, not balance/ledger reads.
    eligible = False
    if player:
        from community.integration import pilot_config, _eligible
        eligible = _eligible(pilot_config(player_id=player.pk), player.pk, timezone.now())
    return {
        "pwa_nav_section": section,
        "pwa_nav_player": bool(player),
        "pwa_nav_wallet": eligible,
    }
