"""V1 bounded, deterministic preference matching; no learned claims."""
from community.experience import KEYS

VERSION = 1

def match_experience(preferences, experience):
    """Return neutral-shrunk utility and weighted evidence coverage.

    Unknown attributes contribute neutral utility, not zero. Low importance
    is not dislike. Scores are ranking utilities, not probabilities.
    """
    preferences = preferences if isinstance(preferences, dict) else {}
    experience = experience if isinstance(experience, dict) else {}
    weights = {k: v for k, v in preferences.items()
               if k in KEYS and type(v) in (int, float) and 1 <= v <= 3}
    total = sum(weights.values())
    if not total:
        return 0.5, 0.0
    known = {k: experience[k] for k in weights if k in experience
             and type(experience[k]) is int and 1 <= experience[k] <= 3}
    coverage = sum(weights[k] for k in known) / total
    utility = 0.5 + sum(weights[k] * ((v - 1) / 2 - 0.5)
                        for k, v in known.items()) / total
    return utility, coverage
