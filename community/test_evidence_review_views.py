from django.test import TestCase, RequestFactory, override_settings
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


    @override_settings(EVIDENCE_BUSINESS_REVIEWS_ENABLED=False)
    def test_database_switch_without_restart(self):
        from community.models import EvidenceReviewRollout
        from community.evidence_review_views import enabled
        self.assertFalse(enabled())
        row = EvidenceReviewRollout.objects.create(enabled=True)
        self.assertTrue(enabled())
        row.enabled = False
        row.save()
        self.assertFalse(enabled())

    @override_settings(EVIDENCE_BUSINESS_REVIEWS_ENABLED=True)
    def test_explicit_off_overrides_environment(self):
        from community.models import EvidenceReviewRollout
        from community.evidence_review_views import enabled
        self.assertTrue(enabled())
        EvidenceReviewRollout.objects.create(enabled=False)
        self.assertFalse(enabled())

    def test_admin_superuser_only(self):
        from types import SimpleNamespace
        from django.contrib.admin.sites import AdminSite
        from community.admin import EvidenceReviewRolloutAdmin
        from community.models import EvidenceReviewRollout
        a = EvidenceReviewRolloutAdmin(EvidenceReviewRollout, AdminSite())
        staff = SimpleNamespace(user=SimpleNamespace(is_active=True, is_superuser=False))
        root = SimpleNamespace(user=SimpleNamespace(is_active=True, is_superuser=True))
        self.assertFalse(a.has_change_permission(staff))
        self.assertFalse(a.has_add_permission(staff))
        self.assertTrue(a.has_add_permission(root))
        EvidenceReviewRollout.objects.create()
        self.assertFalse(a.has_add_permission(root))
        self.assertTrue(a.has_change_permission(root))
        self.assertFalse(a.has_delete_permission(root))
