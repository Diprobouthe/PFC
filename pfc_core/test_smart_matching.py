from django.test import SimpleTestCase
from .smart_matching import match_experience

class SmartMatchingTests(SimpleTestCase):
    def test_cold_start(self):
        self.assertEqual(match_experience({}, {"innovation": 3}), (0.5, 0.0))

    def test_unknown_neutral(self):
        self.assertEqual(match_experience({"innovation": 3}, {}), (0.5, 0.0))

    def test_personalized_order(self):
        a = {"innovation": 3, "quiet": 1}
        b = {"innovation": 1, "quiet": 3}
        for preferences, better, worse in [
            ({"innovation": 3, "quiet": 1}, a, b),
            ({"innovation": 1, "quiet": 3}, b, a),
        ]:
            self.assertGreater(match_experience(preferences, better)[0],
                               match_experience(preferences, worse)[0])

    def test_partial_evidence_shrinks(self):
        self.assertEqual(match_experience({"innovation": 3, "quiet": 3},
                                          {"innovation": 3}), (0.75, 0.5))

    def test_invalid_values_ignored(self):
        self.assertEqual(match_experience({"innovation": True}, {"innovation": 3}), (0.5, 0.0))
