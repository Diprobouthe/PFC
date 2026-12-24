"""Optional review invitation for a recent, verified, unreviewed visit."""
from datetime import timedelta
from django.utils import timezone
from billboard.models import BillboardEntry
from friendly_games.models import PlayerCodename
from community.business_views import _published_businesses
from community.evidence_review_views import enabled
from community.models import EvidenceBusinessReview
from community.review_integration import business_questionnaire, verified_visit

def review_prompt(player):
    if not enabled():
        return None
    player_id = getattr(player, "pk", player)
    code = PlayerCodename.objects.filter(player_id=player_id).values_list("codename", flat=True).first()
    if not code:
        return None
    now = timezone.now()
    # Candidate selection only; existing verified_visit remains authoritative.
    ids = list(BillboardEntry.objects.filter(codename=code, action_type="AT_BUSINESS",
        business_id__isnull=False, created_at__gte=now-timedelta(days=7),
        created_at__lte=now-timedelta(hours=2)).exclude(
        business_id__in=EvidenceBusinessReview.objects.filter(player_id=player_id).values("sponsor_id")
        ).order_by("-created_at").values_list("business_id", flat=True)[:10])
    businesses = _published_businesses().filter(pk__in=ids, is_active=True).in_bulk()
    for pk in dict.fromkeys(ids):
        business = businesses.get(pk)
        if not business:
            continue
        try:
            business_questionnaire(business)
        except ValueError:
            continue
        visit = verified_visit(business, player)
        if visit and now-timedelta(days=7) <= visit.created_at <= now-timedelta(hours=2):
            return business
    return None
