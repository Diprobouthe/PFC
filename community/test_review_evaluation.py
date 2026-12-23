import unittest

from community.review_evaluation import Review, assess, aggregate, eligible_reviews


class EvidenceReviewTests(unittest.TestCase):
    def test_scale_and_missing_evidence(self):
        weights = dict.fromkeys("abcd", 1)
        a = assess(dict(zip("abcd", ["yes", "yes", "no", "unknown"])), weights, 5)
        self.assertAlmostEqual(a.coverage, .75)
        self.assertAlmostEqual(a.score, 1 + 8 / 3)
        self.assertEqual((a.lower, a.upper, a.discrepancy), (3, 4, 1))
        self.assertEqual(assess(dict.fromkeys("abcd", "no"), weights, 1).score, 1)
        self.assertEqual(assess(dict.fromkeys("abcd", "yes"), weights, 5).score, 5)

    def test_mandatory_and_known(self):
        for answers in ({}, {"a": "unknown"}, {"a": "skip"}):
            with self.assertRaises(ValueError):
                assess(answers, {"a": 1}, 3)

    def test_double_gate(self):
        reviews = [Review(str(u), str(b), {"a": "yes"}, 5, True)
                   for u in range(5) for b in range(5)]
        self.assertEqual(len(eligible_reviews(reviews)), 5)
        self.assertEqual(eligible_reviews(reviews[:-1]), {})
        with self.assertRaises(ValueError):
            eligible_reviews(reviews + reviews[:1])
        unverified = Review("4", "4", {"a": "yes"}, 5, False)
        self.assertEqual(eligible_reviews(reviews[:-1] + [unverified]), {})

    def test_same_mean_different_dispersion(self):
        weights = dict.fromkeys("abcd", 1)
        def group(values):
            return [Review(str(i), "b", {k: "yes" if j < v else "no"
                          for j, k in enumerate(weights)}, 3, True)
                    for i, v in enumerate(values)]
        a = aggregate(group([3] * 7 + [4] * 3), weights)
        b = aggregate(group([4] * 8 + [1, 0]), weights)
        self.assertAlmostEqual(a.score, 4.3)
        self.assertAlmostEqual(b.score, 4.3)
        self.assertGreater(b.dispersion, a.dispersion)
        self.assertAlmostEqual(a.effective_sample_size, 10)

    def test_weighting_and_independent_personal_score(self):
        weights = {"a": 1, "b": 1}
        reviews = [Review(str(i), "b", {"a": "yes", "b": "yes"}, 1, True)
                   for i in range(4)]
        reviews.append(Review("4", "b", {"a": "no", "b": "unknown"}, 5, True))
        linear = aggregate(reviews, weights, gamma=1)
        nonlinear = aggregate(reviews, weights, gamma=2)
        self.assertGreater(nonlinear.score, linear.score)
        self.assertLess(nonlinear.effective_sample_size, 5)
        self.assertEqual(nonlinear.question_coverage, 1)
        prior = aggregate(reviews, weights, reviewer_weights={"4": .5})
        self.assertGreater(prior.score, nonlinear.score)

    def test_no_evidence_for_question(self):
        reviews = [Review(str(i), "b", {"a": "yes", "b": "unknown"}, 3, True)
                   for i in range(5)]
        a = aggregate(reviews, {"a": 1, "b": 1})
        self.assertEqual(a.question_coverage, .5)
        self.assertEqual(a.score, 5)
        with self.assertRaises(ValueError):
            aggregate(reviews[:4], {"a": 1, "b": 1})


if __name__ == "__main__":
    unittest.main()
