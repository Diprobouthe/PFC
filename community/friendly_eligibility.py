"""Monetary eligibility only; never modify a sporting result or a venue."""
from datetime import timedelta

MIN_FRIENDLY_DURATION = timedelta(minutes=15)


def eligible_friendly_result(game_id):
    """Use one persisted final result and its venue; no history scan or GPS request."""
    from friendly_games.models import FriendlyGameResult
    result = FriendlyGameResult.objects.select_related("game__court_complex").filter(
        game_id=game_id, game__status="COMPLETED",
        game__validation_status="FULLY_VALIDATED", validation_action="agree",
        submitter_verified=True, validator_verified=True,
    ).first()
    if not result:
        return None
    game = result.game
    if not game.court_complex or not game.court_complex.has_coordinates() or not game.court_complex.allows_venue_rewards():
        return None
    if not game.started_at or not result.submitted_at:
        return None
    if result.submitted_at - game.started_at < MIN_FRIENDLY_DURATION:
        return None
    return result
