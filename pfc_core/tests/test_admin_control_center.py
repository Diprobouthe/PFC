from datetime import timedelta

from django.contrib import admin
from django.contrib.admin.widgets import AutocompleteSelect
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from courts.models import CourtComplex
from friendly_games.models import PlayerCodename
from simple_creator.models import VenueVoucher
from teams.models import Player, Team
from tournaments.admin import StageInline
from tournaments.models import Tournament


class ControlCenterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin_user = User.objects.create_superuser("control-admin", "admin@example.test", "test-password")
        cls.staff = User.objects.create_user("control-staff", is_staff=True)
        cls.member = User.objects.create_user("control-member")
        cls.court = CourtComplex.objects.create(name="CORD — Athens, Greece", description="Community venue")
        cls.used_voucher = VenueVoucher.objects.create(code="USED-CONTROL", court_complex=cls.court, is_used=True)

    def test_native_login_dashboard_classic_and_permissions(self):
        index = reverse("admin:index")
        self.assertRedirects(self.client.get(index), reverse("admin:login") + "?next=" + index)
        self.assertTrue(self.client.login(username="control-admin", password="test-password"))
        response = self.client.get(index)
        self.assertContains(response, "PFC Control Center")
        self.assertContains(response, "Venues &amp; courts")
        self.assertContains(response, "Community Benefits &amp; Market")
        self.assertContains(response, reverse("admin:courts_courtcomplex_changelist"))
        self.assertContains(response, 'id="pfc-admin-record-search"')
        classic = self.client.get(index, {"classic": "1"})
        self.assertContains(classic, "Open PFC Control Center")
        self.assertNotContains(classic, "data-pfc-control-center")
        self.assertContains(classic, reverse("admin:courts_courtcomplex_changelist"))

    def test_limited_staff_only_see_permitted_models_and_search_targets(self):
        self.staff.user_permissions.add(Permission.objects.get(codename="view_courtcomplex", content_type__app_label="courts"))
        self.client.force_login(self.staff)
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, reverse("admin:courts_courtcomplex_changelist"))
        self.assertNotContains(response, reverse("admin:courts_courtcomplex_add"))
        self.assertNotContains(response, reverse("admin:community_sponsor_changelist"))
        self.assertNotContains(response, reverse("admin:auth_user_changelist"))
        self.assertEqual(self.client.get(reverse("admin:courts_courtcomplex_add")).status_code, 403)

    def test_public_admin_links_require_active_django_staff_not_codename(self):
        page = reverse("tournament_list")
        def assert_links(visible):
            response = self.client.get(page)
            assertion = self.assertContains if visible else self.assertNotContains
            assertion(response, 'id="pfc-admin-link"')
            assertion(response, 'id="pfc-admin-footer-link"')
        assert_links(False)
        player = Player.objects.create(name="Control player", team=Team.objects.create(name="Control team"))
        code = PlayerCodename.objects.create(player=player, codename="CTLTEST")
        session = self.client.session
        session["player_codename"] = code.codename
        session["session_active"] = True
        session.save()
        assert_links(False)
        self.client.force_login(self.member)
        assert_links(False)
        self.client.force_login(self.staff)
        assert_links(True)
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        assert_links(False)

    def test_venue_search_native_pagination_and_readonly_used_voucher(self):
        CourtComplex.objects.bulk_create(
            [CourtComplex(name=f"Catalogue venue {i:03}", description="Imported") for i in range(260)]
        )
        self.client.force_login(self.admin_user)
        add = self.client.get(reverse("admin:simple_creator_venuevoucher_add"))
        self.assertContains(add, 'data-field-name="court_complex"')
        self.assertNotContains(add, "Catalogue venue 001")
        params = {"app_label": "simple_creator", "model_name": "venuevoucher", "field_name": "court_complex"}
        url = reverse("admin:autocomplete")
        result = self.client.get(url, {**params, "term": "CORD"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["results"], [{"id": str(self.court.pk), "text": str(self.court)}])
        page = self.client.get(url, {**params, "term": "Catalogue"}).json()
        self.assertTrue(page["pagination"]["more"])
        self.assertLess(len(page["results"]), 260)
        used = self.client.get(reverse("admin:simple_creator_venuevoucher_change", args=[self.used_voucher.pk]))
        self.assertContains(used, self.court.name)
        self.assertNotContains(used, 'data-field-name="court_complex"')
        # The original FK form validation still accepts a valid venue and rejects a missing one.
        request = RequestFactory().get("/")
        request.user = self.admin_user
        form_class = admin.site.get_model_admin(VenueVoucher).get_form(request)
        self.assertTrue(form_class({"code": "NEW-CONTROL", "court_complex": self.court.pk}).is_valid())
        self.assertFalse(form_class({"code": "BAD-CONTROL", "court_complex": 99999999}).is_valid())

    def test_limited_staff_can_still_choose_venue_without_new_permission(self):
        self.staff.user_permissions.add(Permission.objects.get(codename="add_venuevoucher", content_type__app_label="simple_creator"))
        self.client.force_login(self.staff)
        add = self.client.get(reverse("admin:simple_creator_venuevoucher_add"))
        self.assertContains(add, self.court.name)
        self.assertNotContains(add, 'data-field-name="court_complex"')
        request = RequestFactory().get("/")
        request.user = self.staff
        form_class = admin.site.get_model_admin(VenueVoucher).get_form(request)
        self.assertFalse(isinstance(form_class.base_fields["court_complex"].widget.widget, AutocompleteSelect))
        self.assertTrue(form_class({"code": "STAFF-CONTROL", "court_complex": self.court.pk}).is_valid())
        response = self.client.get(reverse("admin:autocomplete"), {
            "app_label": "simple_creator", "model_name": "venuevoucher",
            "field_name": "court_complex", "term": "CORD",
        })
        self.assertEqual(response.status_code, 403)

    def test_multistage_guidance_does_not_change_parent_first_workflow(self):
        self.client.force_login(self.admin_user)
        add = self.client.get(reverse("admin:tournaments_tournament_add"))
        self.assertContains(add, "Save and continue editing")
        self.assertNotContains(add, "Multi-Stage · Step 2")
        request = RequestFactory().get("/")
        request.user = self.admin_user
        tournament_admin = admin.site.get_model_admin(Tournament)
        self.assertNotIn(StageInline, tournament_admin.get_inlines(request))
        tournament = Tournament.objects.create(
            name="Control multi-stage", format="multi_stage", has_doublets=True,
            start_date=timezone.now(), end_date=timezone.now() + timedelta(days=1),
        )
        self.assertIn(StageInline, tournament_admin.get_inlines(request, tournament))
        change = self.client.get(reverse("admin:tournaments_tournament_change", args=[tournament.pk]))
        self.assertContains(change, "Multi-Stage · Step 2")
        self.assertEqual(tournament.stages.count(), 0)
