from django.test import SimpleTestCase, RequestFactory, override_settings
from django.http import Http404
from community.evidence_review_views import ReviewForm, review, owner_reviews
from community.review_questionnaires import questionnaire


class EvidenceInterfaceTests(SimpleTestCase):
    def test_all_answers_and_independent_score_required(self):
        questions = questionnaire(["food"])
        data = {q.key: "yes" for q in questions}
        self.assertFalse(ReviewForm(questions, data).is_valid())
        data["personal_score"] = "4.5"
        self.assertTrue(ReviewForm(questions, data).is_valid())
        data.pop(questions[0].key)
        self.assertFalse(ReviewForm(questions, data).is_valid())

    @override_settings(EVIDENCE_BUSINESS_REVIEWS_ENABLED=False)
    def test_disabled_routes(self):
        request = RequestFactory().get("/")
        with self.assertRaises(Http404):
            review(request, 1)
        with self.assertRaises(Http404):
            owner_reviews(request, "unused")
