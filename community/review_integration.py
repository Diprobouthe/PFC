"""Read-only adapter to existing PFC category and verified visit infrastructure.

Not wired to public views. No rewards, writes or coupon dependencies.
"""
from billboard.models import BillboardEntry
from friendly_games.models import PlayerCodename
from community.review_questionnaires import questionnaire


def business_questionnaire(business):
    return questionnaire(business.categories.values_list("key", flat=True))


def verified_visit(business, player):
    """Return latest recorded verified visit, including completed visits."""
    if player is None or not business.is_active or not business.discoverable:
        return None
    code = PlayerCodename.objects.filter(player=player).values_list("codename", flat=True).first()
    if not code:
        return None
    return business.presence_entries.filter(
        codename=code, action_type="AT_BUSINESS",
        location_verification__in=(
            BillboardEntry.LOCATION_VERIFICATION_NORMAL_RADIUS,
            BillboardEntry.LOCATION_VERIFICATION_ACCURACY_ASSISTED,
            BillboardEntry.LOCATION_VERIFICATION_USER_CONFIRMED_AMBIGUOUS,
            BillboardEntry.LOCATION_VERIFICATION_PARTNER,
        ),
        presence_source__in=(
            BillboardEntry.PRESENCE_SOURCE_MANUAL,
            BillboardEntry.PRESENCE_SOURCE_PARTNER,
        ),
    ).order_by("-created_at", "-pk").first()
