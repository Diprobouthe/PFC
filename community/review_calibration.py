"""Historical reviewer diagnostics; no agreement-as-truth assumption."""
from collections import defaultdict
from dataclasses import dataclass
from math import sqrt

from community.review_evaluation import assess


@dataclass(frozen=True)
class ReviewerProfile:
    businesses: int
    verified_fraction: float
    coverage: float | None
    internal_bias: float | None
    internal_rmse: float | None
    peer_comparisons: int
    peer_bias: float | None
    peer_rmse: float | None
    information_prior: float


def _mean(values):
    return sum(values) / len(values) if values else None


def _rmse(values):
    return sqrt(sum(v * v for v in values) / len(values)) if values else None


def profiles(reviews, weights_by_business, *, exclude_business=None):
    """Use a historical snapshot strictly preceding the target assessment.

    Caller must supply the correct questionnaire version for each business.
    Exclude the target business entirely to avoid circular weighting.
    Peer comparisons use only overlapping known questions, exclude self,
    and require at least four distinct verified peers with overlap.
    Neither peer nor internal discrepancies automatically reduce weight.
    """
    groups = defaultdict(list)
    history = defaultdict(list)
    seen = set()
    for r in reviews:
        if r.business == exclude_business:
            continue
        key = (r.reviewer, r.business)
        if key in seen:
            raise ValueError("Duplicate active review")
        seen.add(key)
        a = assess(r.answers, weights_by_business[r.business], r.personal_score)
        history[r.reviewer].append((r, a))
        if r.verified:
            groups[r.business].append(r)

    result = {}
    for reviewer, entries in history.items():
        valid = [(r, a) for r, a in entries if r.verified]
        coverage = [a.coverage for _, a in valid]
        internal = [a.discrepancy for _, a in valid]
        peer_deltas = []
        for r, a in valid:
            weights = weights_by_business[r.business]
            peers = [p for p in groups[r.business] if p.reviewer != reviewer]
            matched = []
            for p in peers:
                keys = [k for k in weights
                        if r.answers[k] in ("yes", "no")
                        and p.answers[k] in ("yes", "no")]
                if keys:
                    total = sum(weights[k] for k in keys)
                    delta = 4 * sum(weights[k] *
                                    ((r.answers[k] == "yes") - (p.answers[k] == "yes"))
                                    for k in keys) / total
                    matched.append(delta)
            if len(matched) >= 4:
                peer_deltas.append(_mean(matched))
        # Experimental historical information prior: shrink towards neutral
        # with five pseudo-observations. Never punish minority opinions.
        prior = (5 + sum(coverage)) / (5 + len(coverage))
        result[reviewer] = ReviewerProfile(
            len(valid), len(valid) / len(entries), _mean(coverage),
            _mean(internal), _rmse(internal), len(peer_deltas),
            _mean(peer_deltas), _rmse(peer_deltas), prior)
    return result
