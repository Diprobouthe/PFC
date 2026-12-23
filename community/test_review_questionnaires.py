import unittest

from community.review_questionnaires import QUESTIONNAIRES, questionnaire, evaluate


class QuestionnaireTests(unittest.TestCase):
    def test_all_existing_categories(self):
        self.assertEqual(set(QUESTIONNAIRES), {
            "food", "accommodation", "transport", "sports", "shopping",
            "health", "entertainment", "services"})
        for category, questions in QUESTIONNAIRES.items():
            with self.subTest(category=category):
                self.assertIn(len(questions), (5, 6))
                self.assertEqual(len({q.key for q in questions}), len(questions))
                self.assertTrue(all(q.el and q.en and q.weight > 0 for q in questions))
                self.assertEqual(evaluate([category], {q.key: "yes" for q in questions}, 5).score, 5)

    def test_single_category_required(self):
        for keys in ([], ["food", "shopping"], ["unknown"]):
            with self.assertRaises(ValueError):
                questionnaire(keys)

    def test_explicit_missing_is_not_negative(self):
        questions = questionnaire(["food"])
        answers = {q.key: "yes" for q in questions}
        answers[questions[0].key] = "not_noticed"
        result = evaluate(["food"], answers, 5)
        self.assertEqual(result.score, 5)
        self.assertAlmostEqual(result.coverage, 5 / 6)
        del answers[questions[0].key]
        with self.assertRaises(ValueError):
            evaluate(["food"], answers, 5)
