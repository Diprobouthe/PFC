"""Internal write service. Not exposed to public views."""
from django.db import transaction
from django.utils import timezone

from community.models import EvidenceBusinessReview, Sponsor
from community.review_integration import verified_visit
from community.review_questionnaires import VERSION, evaluate


@transaction.atomic
def submit_review(*, business, player, answers, personal_score):
    business = Sponsor.objects.select_for_update().get(pk=business.pk)
    categories = list(business.categories.values_list("key", flat=True))
    assessment = evaluate(categories, answers, personal_score)
    visit = verified_visit(business, player)
    if visit is None or visit.created_at > timezone.now():
        raise ValueError("Verified visit required")
    # Do not silently overwrite the independently committed personal score.
    if EvidenceBusinessReview.objects.filter(sponsor=business, player=player).exists():
        raise ValueError("An active review already exists")
    row = EvidenceBusinessReview.objects.create(
        sponsor=business, player=player, category_key=categories[0],
        questionnaire_version=VERSION, answers=dict(answers),
        personal_score=personal_score, visit_entry_id=visit.pk,
        visit_at=visit.created_at,
    )
    from pfc_core.smart_learning import incorporate_review
    incorporate_review(row)
    return row, assessment
