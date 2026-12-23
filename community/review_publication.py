"""Experimental publication policy, not yet exposed in public UI."""
from dataclasses import dataclass

from community.review_evaluation import assess, aggregate, eligible_reviews
from community.review_calibration import profiles


@dataclass(frozen=True)
class PublishedAssessment:
    assessment: object
    color: str | None


def publication(reviews, weights_by_business, *, historical_reviews=(), target_business=None):
    """Input: current, version-compatible reviews; historical snapshot precedes target.

    No score before both eligibility gates. No color when some questions have
    no evidence. Color describes weighted dispersion, not confidence or truth.
    """
    reviews = list(reviews)
    historical_reviews = list(historical_reviews)
    for r in reviews:
        assess(r.answers, weights_by_business[r.business], r.personal_score)
    result = {}
    for business, group in eligible_reviews(reviews).items():
        if target_business is not None and business != target_business:
            continue
        history = profiles(historical_reviews, weights_by_business, exclude_business=business)
        priors = {key: value.information_prior for key, value in history.items()}
        a = aggregate(group, weights_by_business[business], reviewer_weights=priors)
        # Do not publish a score calculated from an incomplete questionnaire.
        if a.question_coverage < 1 - 1e-12:
            continue
        color = "green" if a.dispersion < .5 else "amber" if a.dispersion < 1 else "red"
        result[business] = PublishedAssessment(a, color)
    return result
