"""Practice shares Billboard's venue and two-hour presence policy."""
import logging
from math import isfinite

from billboard.models import BillboardEntry
from billboard.presence_query import current_player_court_presence
from billboard.presence_prefs import UserPresencePrefs
from courts.models import CourtComplex
from courts.proximity import resolve_presence_venue, VERIFICATION_AMBIGUOUS
from friendly_games.presence_utils import register_players_at_court

logger = logging.getLogger(__name__)


def practice_participants(request, owner, operator):
    """The QR-authorised owner and signed-in operator share the practice venue."""
    return tuple(dict.fromkeys(code for code in (owner, operator) if code))


def resolve_practice_venue(codenames, data):
    """Return (complex, status, candidates, verification) without side effects.

    An existing valid physical presence is sufficient. A virtual venue is
    selected only after a valid reading finds no physical venue.
    """
    known = {}
    for codename in codenames:
        entry = current_player_court_presence(codename).filter(
            court_complex__operational_enabled=True,
            court_complex__latitude__isnull=False,
            court_complex__longitude__isnull=False,
        ).select_related('court_complex').first()
        if entry:
            known[entry.court_complex_id] = entry.court_complex
    if len(known) == 1:
        return next(iter(known.values())), 'physical', [], ''
    if 'location' not in data:
        status = 'location_required' if data.get('resolve_location') else 'unknown'
        return None, status, [], ''
    location = data['location']
    if not isinstance(location, dict):
        return None, 'unknown', [], ''
    try:
        lat = float(location['latitude'])
        lon = float(location['longitude'])
        if not (isfinite(lat) and isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, 'unknown', [], ''
    court, assessment = resolve_presence_venue(
        latitude=lat, longitude=lon, reported_accuracy=location.get('accuracy'),
        confirmed_court_id=location.get('confirmed_court_id'),
    )
    if assessment and assessment.outcome == VERIFICATION_AMBIGUOUS:
        return None, 'ambiguous', [
            {'id': c.pk, 'name': c.name} for c in assessment.overlapping_complexes
        ], ''
    if court and assessment and assessment.allowed:
        return court, 'physical', [], assessment.outcome
    if location.get('confirmed_court_id') is not None:
        return None, 'unknown', [], ''
    # Use the same non-geolocated venue convention as Friendly Games.
    virtuals = list(CourtComplex.objects.filter(
        operational_enabled=True, latitude__isnull=True, longitude__isnull=True
    ).order_by('pk')[:2])
    return (virtuals[0] if len(virtuals) == 1 else None), 'virtual', [], ''


def register_practice_presence(court, codenames, verification):
    """Reuse the Friendly writer; implicit GPS check-ins have manual lifetime.

    Preserve the saved anonymous preference and distinguish Practice in the
    message. No new presence source or schema is required.
    """
    if not court or not court.allows_physical_operation():
        return
    try:
        preferences = dict(UserPresencePrefs.objects.filter(
            codename__in=codenames
        ).values_list('codename', 'last_anonymous_choice'))
        fields = {
            code: {'is_anonymous': preferences.get(code, False),
                   'location_verification': verification}
            for code in codenames
        }
        register_players_at_court(
            court, codenames,
            source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
            message='Court presence confirmed by Practice',
            new_entry_fields=fields,
        )
    except Exception:
        logger.exception('Could not register practice presence at court %s', court.pk)
