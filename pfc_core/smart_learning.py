"""Conservative V1 association estimates from verified reviews, not causal effects."""
from datetime import timedelta
from community.models import EvidenceBusinessReview, SmartPrediction
from teams.models import Player, PlayerProfile

# Only semantically comparable questions. Timing is waiting time in food.
def observations(review):
    mapping = {"clean": "clean"}
    if review.category_key == "food":
        mapping.update(quality="quality", speed="time")
    return {key: review.answers[q] for key, q in mapping.items()
            if review.answers.get(q) in ("yes", "no")}

def estimate(reviews):
    groups = {}
    for review in reviews:
        for key, answer in observations(review).items():
            groups.setdefault((review.category_key, key), {"yes": [], "no": []})[answer].append(review.personal_score)
    result = {}
    for (_category, key), sides in groups.items():
        yes, no = sides["yes"], sides["no"]
        n = min(len(yes), len(no))
        if n < 3:
            continue
        delta = sum(yes)/len(yes) - sum(no)/len(no)
        # Within-category association; shrink towards neutral importance.
        item = result.setdefault(key, {"sum": 0.0, "n": 0})
        item["sum"] += n * max(1.0, min(3.0, 2.0 + delta/2))
        item["n"] += n
    return {key: {"estimate": item["sum"]/item["n"], "n": item["n"]}
            for key, item in result.items()}

def effective_preferences(declared, learned):
    result = dict(declared)
    for key, item in learned.items():
        if key == "_calibration":
            continue
        n = item["n"]
        prior = declared.get(key, 2)
        result[key] = (5 * prior + n * item["estimate"]) / (5+n)
    return result

def incorporate_review(review):
    # Caller is inside the review transaction; serialize profile writers.
    Player.objects.select_for_update().get(pk=review.player_id)
    profile, _ = PlayerProfile.objects.get_or_create(player_id=review.player_id)
    rows = EvidenceBusinessReview.objects.filter(player_id=review.player_id).order_by("-created_at", "-pk")[:200]
    profile.smart_learned = estimate(rows)
    prediction = SmartPrediction.objects.filter(
        player_id=review.player_id, sponsor_id=review.sponsor_id,
        created_at__lt=review.visit_at, review__isnull=True,
        created_at__gte=review.visit_at - timedelta(days=7),
    ).order_by("-created_at").first()
    if prediction:
        prediction.review = review
        prediction.save(update_fields=["review"])
    from .smart_calibration import calibration
    pairs = SmartPrediction.objects.filter(
        player_id=review.player_id, review__isnull=False, version=1,
    ).order_by("-created_at").values_list("utility", "review__personal_score")[:200]
    profile.smart_learned["_calibration"] = calibration(
        (utility, (score-1)/4) for utility, score in pairs)
    profile.save(update_fields=["smart_learned"])
