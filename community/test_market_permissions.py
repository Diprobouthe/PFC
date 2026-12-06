from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.urls import reverse

from .market_permissions import configured_role, effective_role, Role
from .market_services import can_confirm_delivery, is_manager
from .market_redemption import issue_collection_token
from .models import MarketPermission
from .test_market import MarketFixture


class MarketPermissionTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        self.admin = get_user_model().objects.create_superuser(
            username="market-root", email="root@example.test", password="test-pass-123")
        self.add = reverse("admin:community_marketpermission_add")
        self.list = reverse("admin:community_marketpermission_changelist")

    def test_explicit_none_and_downgrade_override_legacy_roles(self):
        with override_settings(COMMUNITY_MARKET_OPERATOR_IDS=str(self.c.pk)):
            self.assertTrue(is_manager(self.a.pk))
            self.assertTrue(can_confirm_delivery(self.c.pk))
            MarketPermission.objects.create(player=self.a, role=Role.OPERATOR)
            MarketPermission.objects.create(player=self.c, role=Role.NONE)
            self.assertFalse(is_manager(self.a.pk))
            self.assertTrue(can_confirm_delivery(self.a.pk))
            self.assertFalse(can_confirm_delivery(self.c.pk))
            MarketPermission.objects.filter(player=self.a).update(role=Role.NONE)
            self.assertFalse(can_confirm_delivery(self.a.pk))

    def test_database_roles_still_require_pilot(self):
        MarketPermission.objects.create(player=self.c, role=Role.MANAGER)
        self.assertTrue(is_manager(self.c.pk))
        with override_settings(COMMUNITY_ECONOMY_ENABLED=False):
            self.assertEqual(effective_role(self.c.pk), Role.NONE)
            self.assertFalse(can_confirm_delivery(self.c.pk))

    def test_admin_grant_change_revoke_and_audit(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.list), "Existing permissions from server configuration")
        self.assertEqual(self.client.post(self.add, {"player": self.c.pk, "role": Role.OPERATOR}).status_code, 302)
        row = MarketPermission.objects.get(player=self.c)
        self.assertEqual(row.updated_by, self.admin)
        self.assertTrue(can_confirm_delivery(self.c.pk))
        self.assertFalse(is_manager(self.c.pk))
        url = reverse("admin:community_marketpermission_change", args=[row.pk])
        # The player is immutable on edit even with a forged form field.
        self.assertEqual(self.client.post(url, {"player": self.b.pk, "role": Role.MANAGER}).status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.player_id, self.c.pk)
        self.assertTrue(is_manager(self.c.pk))
        self.assertEqual(self.client.post(url, {"role": Role.NONE}).status_code, 302)
        self.assertFalse(can_confirm_delivery(self.c.pk))
        self.assertEqual(self.client.post(reverse("admin:community_marketpermission_delete",
                         args=[row.pk]), {"post": "yes"}).status_code, 403)
        self.assertTrue(MarketPermission.objects.filter(pk=row.pk, role=Role.NONE).exists())
        logs = list(LogEntry.objects.filter(user=self.admin, object_id=str(row.pk),
            content_type__app_label="community", content_type__model="marketpermission")
            .values_list("change_message", flat=True))
        self.assertIn("Market role: none → operator", logs)
        self.assertIn("Market role: operator → manager", logs)
        self.assertIn("Market role: manager → none", logs)

    def test_staff_cannot_grant_even_with_model_permissions(self):
        staff = get_user_model().objects.create_user(
            username="ordinary-staff", password="test-pass-123", is_staff=True)
        staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="community", content_type__model="marketpermission"))
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.list).status_code, 403)
        self.assertEqual(self.client.post(self.add, {"player": self.b.pk, "role": Role.MANAGER}).status_code, 403)
        self.assertFalse(MarketPermission.objects.exists())

    def test_revocation_between_preview_and_confirm(self):
        order = self.buy()
        token = issue_collection_token(order)
        permission = MarketPermission.objects.create(player=self.c, role=Role.OPERATOR)
        session = self.client.session
        session["player_codename"] = self.cc
        session.save()
        preview = reverse("community:market_collection_preview")
        confirm = reverse("community:market_collection_confirm")
        self.assertEqual(self.client.post(preview, {"token": token},
                                         content_type="application/json").status_code, 200)
        self.assertEqual(self.client.get(reverse("community:market_manage")).status_code, 404)
        permission.role = Role.NONE
        permission.save(update_fields=["role", "updated_at"])
        self.assertEqual(self.client.post(confirm, {"token": token}).status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
