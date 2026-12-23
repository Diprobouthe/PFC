"""Internal pilot readout. Not yet wired to public views."""
from django.utils import timezone

from community.models import EvidenceBusinessReview
from community.review_evaluation import Review, assess
from community.review_publication import publication
from community.review_questionnaires import VERSION, questionnaire


def business_readout(business, *, as_of=None):
    """Return anonymous aggregate or None. No individual scores or identities.

    Conservative historical cutoff: before the earliest current target review.
    Pilot implementation scans current structured reviews once; not a directory
    bulk endpoint. Old versions and changed categories are excluded.
    """
    as_of = as_of or timezone.now()
    rows = EvidenceBusinessReview.objects.filter(
        sponsor__is_active=True, sponsor__discoverable=True,
        questionnaire_version=VERSION, created_at__lte=as_of,
        visit_at__lte=as_of,
    ).select_related("sponsor").prefetch_related("sponsor__categories")
    reviews, dated, weights, questions = [], [], {}, {}
    for row in rows:
        try:
            keys = [c.key for c in row.sponsor.categories.all()]
            qs = questionnaire(keys)
            if keys[0] != row.category_key or row.visit_at > row.created_at:
                continue
            w = {q.key: q.weight for q in qs}
            assess(row.answers, w, row.personal_score)
        except (ValueError, TypeError):
            continue
        key = str(row.sponsor_id)
        review = Review(str(row.player_id), key, row.answers, row.personal_score, True)
        reviews.append(review)
        dated.append((row.created_at, review))
        weights[key] = w
        questions[key] = qs
    target = str(business.pk)
    dates = [date for date, r in dated if r.business == target]
    if not dates:
        return None
    cutoff = min(dates)
    history = [r for date, r in dated if date < cutoff and r.business != target]
    result = publication(reviews, weights, historical_reviews=history,
                         target_business=target).get(target)
    if result is None:
        return None
    a = result.assessment
    return {
        "score": a.score, "color": result.color,
        "reviewer_count": a.reviewer_count,
        "mean_coverage": a.mean_coverage,
        "effective_sample_size": a.effective_sample_size,
        "dispersion": a.dispersion,
        "questions": [{"key": q.key, "en": q.en, "el": q.el,
                       "positive_fraction": a.question_scores[q.key]}
                      for q in questions[target]],
    }
