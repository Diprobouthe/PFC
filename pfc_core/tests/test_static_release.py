import re
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.files.storage import default_storage
from django.test import TestCase
from django.urls import reverse


class StaticReleaseTests(TestCase):
    def test_versioned_assets_and_upload_storage(self):
        if not settings.PFC_HASH_STATIC:
            self.skipTest("Run with PFC_HASH_STATIC=1 after collectstatic.")
        for path in ("js/nearby_courts.js", "css/styles.css", "pwa/pfc-icon-192.png"):
            with self.subTest(path=path):
                url = staticfiles_storage.url(path)
                self.assertRegex(url, r"\.[0-9a-f]{12}\.")
                self.assertTrue(staticfiles_storage.exists(staticfiles_storage.stored_name(path)))
        self.assertEqual(default_storage.url("business/example.jpg"),
                         settings.MEDIA_URL + "business/example.jpg")

    def test_literal_template_static_references_are_in_manifest(self):
        if not settings.PFC_HASH_STATIC:
            self.skipTest("Run with PFC_HASH_STATIC=1 after collectstatic.")
        pattern = re.compile(r"""{%\s*static\s+['"]([^'"]+)['"]""")
        missing = []
        for path in Path(settings.BASE_DIR).rglob("*"):
            if not path.is_file() or path.suffix not in (".html", ".js"):
                continue
            relative = path.relative_to(settings.BASE_DIR)
            if "templates" not in relative.parts or "staticfiles" in relative.parts:
                continue
            for name in pattern.findall(path.read_text(encoding="utf-8")):
                if name not in staticfiles_storage.hashed_files:
                    missing.append(f"{relative}: {name}")
        self.assertEqual(missing, [], "\n".join(missing))

    def test_public_pages_and_worker_use_same_versioned_urls(self):
        if not settings.PFC_HASH_STATIC:
            self.skipTest("Run with PFC_HASH_STATIC=1 after collectstatic.")
        asset = staticfiles_storage.url("js/nearby_courts.js")
        for route in ("nearby_courts", "community:nearby_businesses"):
            response = self.client.get(reverse(route))
            self.assertContains(response, asset)
        self.assertContains(self.client.get(reverse("home")),
                            staticfiles_storage.url("css/styles.css"))
        self.assertContains(self.client.get(reverse("pwa_service_worker")),
                            staticfiles_storage.manifest_hash)
        self.assertContains(self.client.get(reverse("pwa_service_worker")),
                            staticfiles_storage.url("pwa/offline.html"))
