"""One join-code resolver. Permanent game identity remains FriendlyGame.pk."""
import re
from urllib.parse import urlencode

from django.urls import reverse

from .models import FriendlyGame, JOINABLE_STATUSES


class JoinCodeError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def resolve_join_game(match_number, *, expected_game_id=None, legacy_link=False, lock=False):
    """Resolve a currently joinable code; never redirect an identified old game.

    Code-only manual previews intentionally resolve the current reservation.
    Old links/forms lacking a permanent identity are only safe when there is
    no historical ambiguity. The subsequent POST binds the previewed game ID.
    """
    if not re.fullmatch(r"[0-9]{4}", match_number or ""):
        raise JoinCodeError("invalid", "Enter a four-digit game code.")
    candidates = FriendlyGame.objects.filter(status__in=JOINABLE_STATUSES, match_number=match_number)
    if expected_game_id is not None:
        try:
            expected_game_id = int(expected_game_id)
            if not 0 < expected_game_id <= 9223372036854775807:
                raise ValueError
        except (ValueError, TypeError):
            raise JoinCodeError("not_found", "This game is no longer available.") from None
        candidates = candidates.filter(pk=expected_game_id)
    if lock:
        candidates = candidates.select_for_update()
    game = candidates.first()
    if game is None:
        raise JoinCodeError("not_found", "No game is accepting players with this code.")
    if game.is_expired():
        raise JoinCodeError("expired", "This game code has expired.")
    if legacy_link and expected_game_id is None and FriendlyGame.objects.filter(
        match_number=match_number,
    ).exclude(pk=game.pk).exists():
        raise JoinCodeError("reused", "This code has been reused. Enter the current game code again to confirm the correct game.")
    return game

def join_game_url(game):
    """Existing join page, bound to the permanent identity of the selected game."""
    return reverse("friendly_games:join_game") + "?" + urlencode({
        "match_number": game.match_number,
        "game_id": game.pk,
    })
