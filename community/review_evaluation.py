"""Experimental, dependency-free business review mathematics (not live).

Unknown answers are missing evidence, not negative answers. Personal scores
are diagnostic only. No consensus-based trust penalty or CB transactions.
"""
from dataclasses import dataclass
from math import isfinite, sqrt
from collections import defaultdict

VERSION = "0.1"
MIN_REVIEWER_BUSINESSES = 5
MIN_BUSINESS_REVIEWERS = 5
ANSWERS = {"yes", "no", "unknown", "not_noticed"}


@dataclass(frozen=True)
class Assessment:
    coverage: float
    score: float
    lower: float
    upper: float
    discrepancy: float


def assess(answers, weights, personal_score):
    """All questions must be answered explicitly; at least one must be known."""
    if not weights or set(answers) != set(weights):
        raise ValueError("Answer every question")
    if any(not isfinite(w) or w <= 0 for w in weights.values()):
        raise ValueError("Question weights must be positive and finite")
    if any(a not in ANSWERS for a in answers.values()):
        raise ValueError("Invalid answer")
    if not isfinite(personal_score) or not 1 <= personal_score <= 5:
        raise ValueError("Personal score must be in [1, 5]")
    total = sum(weights.values())
    positive = sum(weights[k] for k, a in answers.items() if a == "yes")
    negative = sum(weights[k] for k, a in answers.items() if a == "no")
    known = positive + negative
    if not known:
        raise ValueError("At least one known answer is required")
    lower = 1 + 4 * positive / total
    upper = 5 - 4 * negative / total
    discrepancy = personal_score - min(upper, max(lower, personal_score))
    return Assessment(known / total, 1 + 4 * positive / known,
                      lower, upper, discrepancy)


@dataclass(frozen=True)
class Review:
    reviewer: str
    business: str
    answers: dict
    personal_score: float
    verified: bool


def eligible_reviews(reviews):
    """Input is validated, current reviews only; reject duplicate identities."""
    seen = set()
    history = defaultdict(set)
    verified = []
    for review in reviews:
        key = (review.reviewer, review.business)
        if key in seen:
            raise ValueError("Duplicate active review")
        seen.add(key)
        if review.verified:
            verified.append(review)
            history[review.reviewer].add(review.business)
    groups = defaultdict(list)
    for review in verified:
        if len(history[review.reviewer]) >= MIN_REVIEWER_BUSINESSES:
            groups[review.business].append(review)
    return {business: group for business, group in groups.items()
            if len(group) >= MIN_BUSINESS_REVIEWERS}


@dataclass(frozen=True)
class BusinessAssessment:
    score: float
    dispersion: float
    raw_dispersion: float
    effective_sample_size: float
    question_coverage: float
    reviewer_count: int
    question_scores: dict
    mean_coverage: float


def aggregate(reviews, weights, *, gamma=2.0, reviewer_weights=None):
    """Aggregate eligible reviews for ONE business and questionnaire version.

    Completeness is penalized nonlinearly; external reviewer weights are
    optional bounded priors, not inferred from agreement. Missing question
    estimates are omitted and explicitly reflected in question coverage.
    Dispersion is weighted population SD of individual observed scores,
    not a confidence interval or a measure of truth.
    """
    reviews = list(reviews)
    if len(reviews) < MIN_BUSINESS_REVIEWERS:
        raise ValueError("Insufficient eligible reviewers")
    if len({r.business for r in reviews}) != 1:
        raise ValueError("Aggregate one business")
    if len({r.reviewer for r in reviews}) != len(reviews):
        raise ValueError("Duplicate reviewer")
    if not all(r.verified for r in reviews):
        raise ValueError("Unverified review")
    if not isfinite(gamma) or gamma < 1:
        raise ValueError("Invalid completeness exponent")
    reviewer_weights = reviewer_weights or {}
    rows = []
    for r in reviews:
        a = assess(r.answers, weights, r.personal_score)
        prior = reviewer_weights.get(r.reviewer, 1.0)
        if not isfinite(prior) or not 0 < prior <= 1:
            raise ValueError("Reviewer prior must be in (0, 1]")
        rows.append((r, a, prior))
    estimates = {}
    for k in weights:
        pairs = [(r.answers[k] == "yes", prior * a.coverage ** (gamma - 1))
                 for r, a, prior in rows if r.answers[k] in {"yes", "no"}]
        if pairs:
            estimates[k] = sum(x * w for x, w in pairs) / sum(w for _, w in pairs)
    covered = sum(weights[k] for k in estimates)
    score = 1 + 4 * sum(weights[k] * q for k, q in estimates.items()) / covered
    mass = [prior * a.coverage ** gamma for _, a, prior in rows]
    scores = [a.score for _, a, _ in rows]
    total = sum(mass)
    center = sum(w * s for w, s in zip(mass, scores)) / total
    raw_center = sum(scores) / len(scores)
    dispersion = sqrt(sum(w * (s - center) ** 2 for w, s in zip(mass, scores)) / total)
    raw = sqrt(sum((s - raw_center) ** 2 for s in scores) / len(scores))
    return BusinessAssessment(score, dispersion, raw,
                              total ** 2 / sum(w * w for w in mass),
                              covered / sum(weights.values()), len(rows), estimates,
                              sum(a.coverage for _, a, _ in rows) / len(rows))
