from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from .models import ShotSession
from .views import (
    AchievementListView, ShotSessionViewSet, UserStatsView,
    active_session, end_all_active_sessions, match_sessions,
)


class ShootingAuthenticationTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.owner = get_user_model().objects.create_user(username="shot-owner")
        self.other = get_user_model().objects.create_user(username="shot-other")
        self.session = ShotSession.objects.create(user=self.owner, mode="practice")

    def test_anonymous_personal_endpoints_denied_before_session_query(self):
        pk = str(self.session.pk)
        cases = [
            (active_session, "get", {}, {}),
            (UserStatsView.as_view(), "get", {}, {}),
            (end_all_active_sessions, "post", {}, {}),
            (match_sessions, "get", {}, {"match_id": uuid4()}),
            (ShotSessionViewSet.as_view({"get": "list"}), "get", {}, {}),
            (ShotSessionViewSet.as_view({"post": "create"}), "post", {"mode": "practice"}, {}),
            (ShotSessionViewSet.as_view({"get": "retrieve"}), "get", {}, {"pk": pk}),
            (ShotSessionViewSet.as_view({"delete": "destroy"}), "delete", {}, {"pk": pk}),
            (ShotSessionViewSet.as_view({"post": "event"}), "post", {"is_hit": True}, {"pk": pk}),
        ]
        for view, method, data, kwargs in cases:
            with self.subTest(method=method, view=view.__name__, kwargs=kwargs):
                request = getattr(self.factory, method)("/api/shoot/", data)
                response = view(request, **kwargs)
                self.assertIn(response.status_code, (401, 403))
        self.assertEqual(ShotSession.objects.count(), 1)
        self.session.refresh_from_db()
        self.assertTrue(self.session.is_active)

    def test_authenticated_user_without_session_gets_not_found(self):
        request = self.factory.get("/api/shoot/active-session/")
        force_authenticate(request, user=self.other)
        self.assertEqual(active_session(request).status_code, 404)

    def test_authenticated_owner_can_end_own_session(self):
        request = self.factory.post("/api/shoot/end-all-sessions/")
        force_authenticate(request, user=self.owner)
        response = end_all_active_sessions(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["ended_sessions"], 1)
        self.session.refresh_from_db()
        self.assertFalse(self.session.is_active)

    def test_authenticated_creation_preserves_ownership(self):
        request = self.factory.post("/api/shoot/sessions/", {"mode": "practice"})
        force_authenticate(request, user=self.other)
        response = ShotSessionViewSet.as_view({"post": "create"})(request)
        self.assertEqual(response.status_code, 201)
        self.assertTrue(ShotSession.objects.filter(user=self.other, is_active=True).exists())

    def test_public_achievement_catalog_remains_available(self):
        response = AchievementListView.as_view()(self.factory.get("/api/shoot/achievements/"))
        self.assertEqual(response.status_code, 200)
