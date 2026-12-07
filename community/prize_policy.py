"""Version 1: a fixed budget, independent of the number of awards.

Mêlée weights reproduce the Great Journey scale, not its event multipliers
or dividend/Keep All rules. All distinctions accumulate. Integer allocation
is deterministic and conserves every milli-credit.
"""
from collections import defaultdict

PODIUM = {1: 3, 2: 2, 3: 1}


def allocate(units, weights):
    weights = {key: value for key, value in weights.items() if value > 0}
    if not weights or not units:
        return {}
    denominator = sum(weights.values())
    parts = {key: units * weight // denominator for key, weight in weights.items()}
    leftover = units - sum(parts.values())
    order = sorted(weights, key=lambda key: (-(units * weights[key] % denominator), key))
    for key in order[:leftover]:
        parts[key] += 1
    return {key: value for key, value in parts.items() if value}


def melee_weights(histories, stats):
    """Use frozen rank and finalized event stats, not subsequent ratings."""
    from fractions import Fraction
    if not stats:
        return {}
    top = max(s.points_scored for s in stats)
    best = max((Fraction(s.wins, s.matches_played) for s in stats
                if s.matches_played >= 3), default=Fraction(0))
    weights = {}
    for s in stats:
        streak = s.best_performance
        weight = 10 if streak >= 5 else 7 if streak == 4 else 4 if streak == 3 else 0
        if top > 0 and s.points_scored == top:
            weight += 6
        if (s.matches_played >= 3 and best >= Fraction(4, 5)
                and Fraction(s.wins, s.matches_played) == best):
            weight += 6
        weight += PODIUM.get(histories[s.player_id].melee_final_rank, 0)
        if weight:
            weights[s.player_id] = weight
    return weights


def team_distribution(units, groups):
    """Each rank has a fixed share. Tied teams split that rank's share.

    Missing official places are returned to funder rather than invented.
    groups: rank -> list of (team ID, actual player IDs).
    """
    pots = allocate(units, PODIUM)
    recipients = defaultdict(int)
    for rank, teams in groups.items():
        valid = {team_id: sorted(set(players)) for team_id, players in teams if players}
        for team_id, share in allocate(pots.get(rank, 0), {i: 1 for i in valid}).items():
            for pid, amount in allocate(share, {p: 1 for p in valid[team_id]}).items():
                recipients[pid] += amount
    return dict(recipients)
