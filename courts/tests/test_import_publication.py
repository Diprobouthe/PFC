from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from courts.import_staging import stage_candidate
from courts.import_publication import publish_candidates
from courts.models import Court, CourtComplex, CourtImportCandidate
from simple_creator.venue_policy import resolve_venue


class ImportPublicationTests(TestCase):
    def stage(self, external_id="1", **overrides):
        values = dict(source="reviewed-source", external_id=external_id, name="Imported courts",
                      latitude="35.000000", longitude="10.000000",
                      timezone_name="Europe/Paris", attribution="Source attribution")
        return stage_candidate(**{**values, **overrides}, dry_run=False)[0]

    def test_preview_publish_replay_and_visibility(self):
        candidate = self.stage()
        self.assertEqual(publish_candidates([candidate.pk])[0].status, "ready")
        self.assertFalse(CourtComplex.objects.exists())
        self.assertEqual(publish_candidates([candidate.pk], apply=True)[0].status, "published")
        candidate.refresh_from_db()
        venue = candidate.published_complex
        self.assertTrue(venue.discoverable)
        self.assertFalse(venue.operational_enabled)
        self.assertFalse(venue.community_rewards_enabled)
        self.assertIsNone(venue.public_accessibility)
        self.assertIsNone(venue.has_shadow_daytime)
        self.assertIsNone(venue.has_night_lighting)
        self.assertEqual(venue.description, candidate.attribution)
        self.assertFalse(Court.objects.exists())
        self.assertIsNone(resolve_venue(venue.pk))
        self.assertEqual(publish_candidates([candidate.pk], apply=True)[0].status, "already_published")
        self.assertEqual(CourtComplex.objects.count(), 1)
        self.assertContains(self.client.get(reverse("court_complex_list")), venue.name)
        detail = self.client.get(reverse("court_complex_detail", args=[venue.pk]))
        self.assertContains(detail, "Source attribution")
        self.assertContains(detail, "Unknown")
        self.assertFalse(detail.context["live_venue"]["is_physical"])
        venue.discoverable = False
        venue.save(update_fields=["discoverable"])
        self.assertNotContains(self.client.get(reverse("court_complex_list")), venue.name)
        self.assertEqual(self.client.get(reverse("court_complex_detail", args=[venue.pk])).status_code, 404)

    def test_legacy_and_cross_source_nearby_candidates_require_review(self):
        legacy = CourtComplex.objects.create(name="Legacy club", latitude=35, longitude=10)
        a = self.stage()
        b = self.stage("2", source="second-source", longitude="10.000100")
        self.assertEqual([r.status for r in publish_candidates([a.pk,b.pk], apply=True)],
                         ["review_duplicate", "review_duplicate"])
        self.assertEqual(CourtComplex.objects.count(), 1)
        legacy.delete()
        self.assertEqual([r.status for r in publish_candidates([a.pk,b.pk])],
                         ["ready", "review_duplicate"])
        self.assertEqual([r.status for r in publish_candidates([a.pk,b.pk], apply=True)],
                         ["published", "review_duplicate"])
        self.assertEqual(CourtComplex.objects.count(), 1)
        self.assertEqual(publish_candidates([b.pk], apply=True)[0].status, "review_duplicate")

    def test_invalid_virtual_reserved_and_bounded_selection(self):
        from django.core.exceptions import ValidationError
        candidate = self.stage(name="PFC Virtual Courts")
        self.assertEqual(publish_candidates([candidate.pk], apply=True)[0].status, "invalid")
        with self.assertRaises(ValidationError):
            publish_candidates(list(range(1,202)), apply=True)
        self.assertFalse(CourtComplex.objects.exists())

    def test_csv_dry_run_atomic_stage_and_publish_commands(self):
        header = "source,external_id,name,latitude,longitude,timezone_name,attribution\n"
        row = "provider,1,Venue,35,10,Europe/Paris,Attribution\n"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "court.csv"
            path.write_text(header + row)
            out = StringIO()
            call_command("stage_courts", str(path), stdout=out)
            self.assertIn("DRY RUN", out.getvalue())
            self.assertFalse(CourtImportCandidate.objects.exists())
            path.write_text(header + row + "provider,2,Bad,999,10,Europe/Paris,Attribution\n")
            with self.assertRaises(CommandError):
                call_command("stage_courts", str(path), apply=True)
            self.assertFalse(CourtImportCandidate.objects.exists())
            path.write_text(header + row)
            call_command("stage_courts", str(path), apply=True, stdout=out)
            call_command("stage_courts", str(path), apply=True, stdout=out)
            candidate = CourtImportCandidate.objects.get()
            call_command("publish_courts", candidate.pk, stdout=out)
            self.assertFalse(CourtComplex.objects.exists())
            call_command("publish_courts", candidate.pk, apply=True, stdout=out)
            self.assertEqual(CourtComplex.objects.count(), 1)

    def test_admin_preview_and_confirm(self):
        candidate = self.stage()
        admin = get_user_model().objects.create_superuser("importadmin", "import@example.test", "password")
        self.client.force_login(admin)
        url = reverse("admin:courts_courtimportcandidate_changelist")
        payload = {"action": "publish_reviewed", "_selected_action": [candidate.pk], "index": "0"}
        preview = self.client.post(url, payload)
        self.assertContains(preview, "Publish ready entries")
        self.assertFalse(CourtComplex.objects.exists())
        self.assertEqual(self.client.post(url, {**payload, "confirm_publish": "yes"}).status_code, 302)
        candidate.refresh_from_db()
        self.assertIsNotNone(candidate.published_complex_id)

    def test_ten_thousand_catalogue_only_records_do_not_enter_play(self):
        from unittest.mock import patch
        from courts.proximity import resolve_presence_venue
        from pfc_core.geography import distance_metres
        real = CourtComplex.objects.create(name="Local operational", latitude=35, longitude=10,
                                           discoverable=True)
        real.courts.add(Court.objects.create(number=990001))
        CourtComplex.objects.bulk_create([
            CourtComplex(name=f"Catalogue {i:05d}", latitude=35, longitude=10,
                         discoverable=True, operational_enabled=False, community_rewards_enabled=False,
                         public_accessibility=None)
            for i in range(10000)
        ], batch_size=500)
        with patch("courts.proximity.distance_metres", wraps=distance_metres) as distance:
            selected, _ = resolve_presence_venue(latitude=35, longitude=10)
            self.assertEqual(selected.pk, real.pk)
            self.assertEqual(distance.call_count, 1)
        directory = self.client.get(reverse("court_complex_list"))
        self.assertEqual(len(directory.context["page_obj"]), 12)
        self.assertTrue(directory.context["page_obj"].has_next())
        result = self.client.get(reverse("simple_creator_venue_search")).json()
        self.assertEqual([v["id"] for v in result["venues"]], [real.pk])
        self.assertEqual(Court.objects.count(), 1)

    def test_admin_csv_upload_requires_permission_and_dry_run(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        user = get_user_model().objects.create_superuser("uploadadmin", "upload@example.test", "password")
        url = reverse("admin:courts_courtimportcandidate_upload")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(user)
        sample = b"source,external_id,name,latitude,longitude,timezone_name,attribution\nprovider,1,Venue,35,10,Europe/Paris,Attribution\n"
        for mode, expected in (("preview", 0), ("stage", 1)):
            upload = SimpleUploadedFile("venues.csv", sample, content_type="text/csv")
            response = self.client.post(url, {"csv_file": upload, "submit_mode": mode})
            self.assertContains(response, "1 new")
            self.assertEqual(CourtImportCandidate.objects.count(), expected)
            self.assertFalse(CourtComplex.objects.exists())

    def test_bulk_stage_uses_bounded_number_of_queries(self):
        from courts.import_csv import stage_csv
        header = "source,external_id,name,latitude,longitude,timezone_name,attribution\n"
        rows = "".join(f"provider,{i},Venue {i},35,10,Europe/Paris,Attribution\n" for i in range(400))
        # Two source-ID batches + savepoint/release; not a query per row.
        with self.assertNumQueries(4):
            self.assertEqual(stage_csv(StringIO(header + rows)), (400, 0))
        self.assertFalse(CourtImportCandidate.objects.exists())
        self.assertEqual(stage_csv(StringIO(header + rows), apply=True), (400, 0))
        self.assertEqual(stage_csv(StringIO(header + rows), apply=True), (0, 400))
        self.assertEqual(CourtImportCandidate.objects.count(), 400)


class ConcurrentPublicationTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_disjoint_batches_cannot_publish_nearby_duplicates(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import connections

        common = dict(name="Nearby venue", latitude="35.000000", longitude="10.000000",
                      timezone_name="Europe/Paris", attribution="Reviewed", dry_run=False)
        a = stage_candidate(source="source-a", external_id="1", **common)[0]
        b = stage_candidate(source="source-b", external_id="1", **common)[0]
        barrier = Barrier(2)

        def publish(pk):
            try:
                barrier.wait(timeout=10)
                return publish_candidates([pk], apply=True)[0].status
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(publish, [a.pk, b.pk]))
        self.assertCountEqual(outcomes, ["published", "review_duplicate"])
        self.assertEqual(CourtComplex.objects.count(), 1)


class VenueContactTests(TestCase):
    def test_public_contact_prefills_venue_identity_without_sending_email(self):
        from urllib.parse import urlsplit, parse_qs
        from django.test import override_settings
        from django.core import mail

        with override_settings(PFC_VENUE_CONTACT_EMAIL="public@example.test",
                               ADMINS=[("Admin", "private@example.test")]):
            for operational in (False, True):
                venue = CourtComplex.objects.create(
                    name="Club & courts", discoverable=True, operational_enabled=operational,
                    latitude=35, longitude=10,
                )
                response = self.client.get(reverse("court_complex_detail", args=[venue.pk]))
                self.assertContains(response, "Contact PFC")
                url = urlsplit(response.context["venue_contact_url"])
                self.assertEqual((url.scheme, url.path), ("mailto", "public@example.test"))
                values = parse_qs(url.query)
                self.assertEqual(values["subject"], [f"PFC venue enquiry #{venue.pk}"])
                self.assertIn(f"PFC ID: {venue.pk}", values["body"][0])
                self.assertIn(venue.name, values["body"][0])
                self.assertNotContains(response, "private@example.test")
        self.assertEqual(len(mail.outbox), 0)
