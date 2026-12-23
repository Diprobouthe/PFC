import unittest

from community.review_evaluation import Review
from community.review_publication import publication


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.weights = {str(b): {str(q): 1 for q in range(4)} for b in range(5)}

    def rows(self, scores):
        return [Review(str(u), str(b),
                       {str(q): "yes" if q < score - 1 else "no" for q in range(4)},
                       score, True)
                for u, score in enumerate(scores) for b in range(5)]

    def test_double_gate(self):
        rows = self.rows([5] * 5)
        self.assertEqual(len(publication(rows, self.weights)), 5)
        self.assertEqual(publication(rows[:-1], self.weights), {})

    def test_same_score_different_color(self):
        a = publication(self.rows([4] * 7 + [5] * 3), self.weights)["0"]
        b = publication(self.rows([5] * 8 + [2, 1]), self.weights)["0"]
        self.assertAlmostEqual(a.assessment.score, b.assessment.score)
        self.assertEqual(a.color, "green")
        self.assertEqual(b.color, "red")

    def test_missing_question_not_published(self):
        rows = [Review(r.reviewer, r.business, dict(r.answers, **{"0": "unknown"}),
                       r.personal_score, True) for r in self.rows([5] * 5)]
        self.assertEqual(publication(rows, self.weights), {})
