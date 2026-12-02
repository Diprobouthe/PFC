"""Data-driven pointing scenario pack; coordinates in cm, positive y toward thrower.

Each attempt is independent: restore the jack and obstacle boules before throwing.
Use normal pointing outcomes measured relative to the jack after the throw.
The diagrams are plan views, not ball trajectories.
"""

PACK_ID = 'pointing_tactical'
ATTEMPTS_PER_SCENARIO = 4
POINTS = {'perfect': 5, 'good': 3, 'fair': 1, 'far': 0}

# Five starting layouts, keeping the same target and existing pointing outcomes.
SCENARIOS = [
    dict(number=1, label='Over the Guard', label_el='Πίσω από το εμπόδιο',
         description='Point close to the jack with a guarding boule in front.',
         description_el='Πλάσαρε κοντά στο μπιλί με μία μπάλα μπροστά του.',
         boules=[(0, 25)]),
    dict(number=2, label='The Needle', label_el='Η βελόνα',
         description='Reach the jack between two guarding boules.',
         description_el='Πλάσαρε κοντά στο μπιλί ανάμεσα σε δύο μπάλες.',
         boules=[(-10, 20), (10, 20)]),
    dict(number=3, label='The Side Door', label_el='Η πλαϊνή δίοδος',
         description='Find a route to the jack around a staggered pair of boules.',
         description_el='Βρες διαδρομή προς το μπιλί γύρω από δύο διαδοχικά εμπόδια.',
         boules=[(0, 35), (-12, 16)]),
    dict(number=4, label='The Pocket', label_el='Η τσέπη',
         description='Point into the pocket between boules surrounding the jack.',
         description_el='Πλάσαρε στον διαθέσιμο χώρο ανάμεσα στις μπάλες γύρω από το μπιλί.',
         boules=[(-13, 0), (13, 0), (0, -16)]),
    dict(number=5, label='The Last Chance', label_el='Η τελευταία ευκαιρία',
         description='Point close to the jack in a crowded end. Treat each throw as your last.',
         description_el='Πλάσαρε κοντά στο μπιλί σε συνθήκες με πολλές μπάλες. Κάθε ρίψη είναι η τελευταία σου.',
         boules=[(-12, 0), (12, 0), (0, 18), (0, -15)]),
]
TOTAL_ATTEMPTS = len(SCENARIOS) * ATTEMPTS_PER_SCENARIO
MAX_SCORE = TOTAL_ATTEMPTS * max(POINTS.values())


def scenario_for_attempt(completed):
    """Return next scenario (one-based), or None when the pack is complete."""
    if not 0 <= completed < TOTAL_ATTEMPTS:
        return None
    return SCENARIOS[completed // ATTEMPTS_PER_SCENARIO]['number']


def pack_config():
    return dict(scenarios=SCENARIOS, attempts=ATTEMPTS_PER_SCENARIO,
                total=TOTAL_ATTEMPTS, max_score=MAX_SCORE, points=POINTS)


def pack_score(shots):
    return sum(POINTS.get(shot.outcome, 0) for shot in shots)


def pack_breakdown(shots):
    shots = list(shots)
    return [
        dict(scenario=scenario,
             attempts=sum(shot.atelier == scenario['number'] for shot in shots),
             score=pack_score(shot for shot in shots if shot.atelier == scenario['number']),
             max_score=ATTEMPTS_PER_SCENARIO * max(POINTS.values()))
        for scenario in SCENARIOS
    ]
