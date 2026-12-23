import unittest

from community.review_calibration import profiles
from community.review_evaluation import Review


class ReviewerCalibrationTests(unittest.TestCase):
    def test_minority_is_not_penalized(self):
        rows = [Review(str(i), "b", {"a": "yes"}, 5, True) for i in range(4)]
        rows.append(Review("minority", "b", {"a": "no"}, 1, True))
        p = profiles(rows, {"b": {"a": 1}})
        self.assertEqual(p["minority"].peer_bias, -4)
        self.assertEqual(p["minority"].information_prior, 1)
        self.assertEqual(p["0"].peer_bias, 1)

    def test_missing_and_internal_bias(self):
        rows = [Review("u", "b", {"a": "yes", "b": "unknown"}, 1, True)]
        p = profiles(rows, {"b": {"a": 1, "b": 1}})["u"]
        self.assertEqual(p.coverage, .5)
        self.assertEqual(p.internal_bias, -2)
        self.assertIsNone(p.peer_bias)
        self.assertAlmostEqual(p.information_prior, 5.5 / 6)

    def test_exclude_target_and_unverified(self):
        rows = [Review("u", "target", {"a": "no"}, 5, True),
                Review("u", "past", {"a": "yes"}, 5, False)]
        p = profiles(rows, {"past": {"a": 1}}, exclude_business="target")["u"]
        self.assertEqual(p.businesses, 0)
        self.assertEqual(p.verified_fraction, 0)
        self.assertIsNone(p.coverage)
        self.assertEqual(p.information_prior, 1)

    def test_compare_only_overlapping_evidence(self):
        rows = [Review(str(i), "b", {"a": "yes", "b": "no"}, 3, True)
                for i in range(4)]
        rows.append(Review("u", "b", {"a": "yes", "b": "unknown"}, 5, True))
        p = profiles(rows, {"b": {"a": 1, "b": 1}})["u"]
        self.assertEqual(p.peer_bias, 0)
        self.assertEqual(p.peer_comparisons, 1)

    def test_duplicate_rejected(self):
        r = Review("u", "b", {"a": "yes"}, 5, True)
        with self.assertRaises(ValueError):
            profiles([r, r], {"b": {"a": 1}})
