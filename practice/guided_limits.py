"""Attempt budgets for existing guided shooting sessions."""

THREE_BOULE_DRILLS = frozenset({'tactical', 'sequence', 'hidden_target'})
OFFICIAL_DRILL = 'tir_de_precision'
GUIDED_DRILLS = THREE_BOULE_DRILLS | {OFFICIAL_DRILL}


def attempts_per_atelier(drill_type):
    return 3 if drill_type in THREE_BOULE_DRILLS else 4


def total_attempts(drill_type):
    return 5 * attempts_per_atelier(drill_type)


def max_score(drill_type):
    return 5 * total_attempts(drill_type)
