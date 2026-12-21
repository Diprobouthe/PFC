import json
from unittest.mock import patch
from xml.etree import ElementTree

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils.html import escape

from pfc_core import public_docs


class PublicDocumentationTests(SimpleTestCase):
    # The legacy global maintenance middleware periodically updates the DB.
    # Isolate that pre-existing behavior to verify these read-only pages do not.
    def setUp(self):
        patcher = patch("shooting.middleware.ShotTrackerSessionCleanupMiddleware.__call__",
                        lambda middleware, request: middleware.get_response(request))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_all_locales_and_topics_are_public_and_self_canonical(self):
        self.client.cookies["django_language"] = "el"
        for lang in public_docs.LANGUAGES:
            for topic in public_docs.TOPICS:
                with self.subTest(lang=lang, topic=topic):
                    path = public_docs.doc_path(lang, topic)
                    response = self.client.get(path, HTTP_ACCEPT_LANGUAGE="fr-CA")
                    self.assertContains(response, f'<html lang="{lang}">')
                    self.assertEqual(response.headers["Content-Language"], lang)
                    self.assertContains(response, escape(public_docs.CONTENT[lang]["pages"][topic]["paragraphs"][0]))
                    self.assertContains(response, f'rel="canonical" href="{public_docs.doc_url(lang, topic)}"')
                    for alt_lang in public_docs.LANGUAGES:
                        self.assertContains(response, f'hreflang="{alt_lang}" href="{public_docs.doc_url(alt_lang, topic)}"')
                    self.assertContains(response, f'hreflang="x-default" href="{public_docs.doc_url("en", topic)}"')
                    payload = response.content.decode().split('<script type="application/ld+json">', 1)[1].split('</script>', 1)[0]
                    schema = json.loads(payload)
                    page = public_docs.CONTENT[lang]["pages"][topic]
                    summary = public_docs.CONTENT[lang]["pages"]["overview"]["description"]
                    self.assertEqual(schema["inLanguage"], lang)
                    self.assertEqual(schema["description"], page["description"])
                    self.assertEqual(schema["mainEntity"]["applicationCategory"], "SportsApplication")
                    self.assertEqual(schema["mainEntity"]["description"], summary)
                    self.assertContains(response, f'<meta name="description" content="{escape(page["description"])}">')
                    self.assertContains(response, f'<meta property="og:description" content="{escape(page["description"])}">')
                    self.assertNotContains(response, "noindex")
                    self.assertNotContains(response, "csrfmiddlewaretoken")

    def test_crawlers_and_humans_receive_same_content(self):
        path = public_docs.doc_path("th", "training")
        human = self.client.get(path, HTTP_USER_AGENT="Mozilla/5.0")
        bot = self.client.get(path, HTTP_USER_AGENT="Googlebot")
        self.assertEqual(human.content, bot.content)

    def test_language_content_matches_topic_inventory(self):
        for lang in public_docs.LANGUAGES:
            self.assertEqual(set(public_docs.CONTENT[lang]["pages"]), set(public_docs.TOPICS))
            for page in public_docs.CONTENT[lang]["pages"].values():
                self.assertTrue(page["title"])
                self.assertTrue(page["description"])
                self.assertGreaterEqual(len(page["paragraphs"]), 2)

    def test_community_workflow_is_available_in_every_language(self):
        for lang in public_docs.LANGUAGES:
            response = self.client.get(public_docs.doc_path(lang, "community"))
            for paragraph in public_docs.CONTENT[lang]["pages"]["community"]["paragraphs"]:
                self.assertContains(response, escape(paragraph))
            for term in ("CB", "QR", "Bronze", "Silver", "Gold", "Wallet"):
                self.assertContains(response, term)

    def test_autonomy_smart_and_inclusion_are_public_in_every_language(self):
        for lang in public_docs.LANGUAGES:
            for topic, terms in (
                ("organization", ("Super Mêlée", "Snake Draft", "CB", "Create", "Start")),
                ("smart", ("Smart", "QR")),
                ("inclusion", ("ΚΑΠΗ" if lang == "el" else "KAPI", "OpenAI", "Manus AI")),
            ):
                response = self.client.get(public_docs.doc_path(lang, topic))
                for term in terms:
                    self.assertContains(response, term)
                for paragraph in public_docs.CONTENT[lang]["pages"][topic]["paragraphs"]:
                    self.assertContains(response, escape(paragraph))

    def test_entry_redirect_invalid_locale_topic_and_read_only(self):
        self.assertRedirects(self.client.get("/docs/"), "/docs/en/", status_code=301, fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/docs/en/overview/"), "/docs/en/", status_code=301, fetch_redirect_response=False)
        self.assertEqual(self.client.get("/docs/xx/").status_code, 404)
        self.assertEqual(self.client.get("/docs/en/missing/").status_code, 404)
        self.assertEqual(self.client.post("/docs/en/").status_code, 405)
        self.assertEqual(self.client.head("/docs/th/").status_code, 200)

    def test_social_mission_and_single_future_sports_reference_per_locale(self):
        terms = {
            "en": ("AI-powered sports", "pétanque", "Community Benefits", "local commerce", "KAPI",
                   "other sports", "does not rule out"),
            "fr": ("intelligence artificielle", "pétanque", "Community Benefits", "commerce local", "KAPI",
                   "d’autres sports", "n’exclut pas"),
            "el": ("τεχνητή νοημοσύνη", "πετάνκ", "Community Benefits", "τοπική αγορά", "ΚΑΠΗ",
                   "άλλα αθλήματα", "δεν αποκλείει"),
            "th": ("ปัญญาประดิษฐ์", "เปตอง", "Community Benefits", "ธุรกิจท้องถิ่น", "KAPI",
                   "กีฬาอื่น", "ไม่ปิดกั้น"),
        }
        for lang, words in terms.items():
            mission, sport, rewards, commerce, seniors, expansion, caveat = words
            pages = public_docs.CONTENT[lang]["pages"]
            overview = pages["overview"]
            response = self.client.get(public_docs.doc_path(lang))
            for term in (mission, sport, rewards, commerce, seniors):
                self.assertContains(response, term)
            for paragraph in overview["paragraphs"]:
                self.assertContains(response, escape(paragraph))
            appearances = [
                topic for topic, page in pages.items()
                for value in (page["title"], page["description"], *page["paragraphs"])
                if expansion in value
            ]
            self.assertEqual(appearances, ["development"])
            self.assertIn(caveat, pages["development"]["paragraphs"][-1])

    def test_sitemap_and_machine_readable_content(self):
        response = self.client.get(reverse("pfc_public_sitemap"))
        self.assertEqual(response.status_code, 200)
        root = ElementTree.fromstring(response.content)
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locations = {item.text for item in root.findall("s:url/s:loc", ns)}
        self.assertEqual(locations, {public_docs.ORIGIN + "/"} | {
            public_docs.doc_url(lang, topic) for lang in public_docs.LANGUAGES for topic in public_docs.TOPICS
        })
        robots = self.client.get(reverse("pfc_public_robots"))
        self.assertContains(robots, public_docs.ORIGIN + "/sitemap.xml")
        index = self.client.get(reverse("pfc_public_llms"))
        full = self.client.get(reverse("pfc_public_llms_full"))
        for topic in public_docs.TOPICS:
            self.assertContains(index, public_docs.doc_url("en", topic))
            self.assertContains(full, public_docs.CONTENT["en"]["pages"][topic]["paragraphs"][0])
        self.assertContains(index, public_docs.doc_url("th"))
        overview = public_docs.CONTENT["en"]["pages"]["overview"]
        self.assertContains(index, overview["description"])
        for paragraph in overview["paragraphs"][:3]:
            self.assertContains(index, paragraph)
        for paragraph in overview["paragraphs"]:
            self.assertContains(full, paragraph)
        self.assertNotContains(index, "other sports")
        self.assertContains(full, "other sports", count=1)
