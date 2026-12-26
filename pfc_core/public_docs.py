"""Public, locale-addressable PFC documentation; no player data or AI calls."""
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_safe

ORIGIN = "https://www.pfc.events"
REVIEWED = "2026-12-26"
CONTENT = json.loads(Path(__file__).with_name("public_docs_content.json").read_text(encoding="utf-8"))
LANGUAGES = ("en", "fr", "el", "th")
TOPICS = ("overview", "organization", "smart", "tournaments", "ratings", "training", "courts", "community", "inclusion", "ai", "development")
REPOSITORY = "https://github.com/Diprobouthe/PFC"
UMP = "https://chatgpt.com/g/g-67b6e4fb426881918b6bb98d4b0238e0-peta-ump"
APP_ROUTES = {
    "overview": ("home",),
    "organization": ("tournament_list",),
    "smart": ("home",),
    "inclusion": ("home",),
    "tournaments": ("tournament_list", "live_scores_list"),
    "ratings": ("player_leaderboard",),
    "training": ("practice:practice_home",),
    "courts": ("court_complex_list",),
    "community": ("community:business_directory",),
}
APP_LABELS = {
    "en": ("PFC home", "Tournaments", "Live scores", "Player leaderboard", "Practice", "Court complex", "Business directory"),
    "fr": ("Accueil PFC", "Tournois", "Scores en direct", "Classement des joueurs", "Entraînement", "Sites de pratique", "Annuaire des partenaires"),
    "el": ("Αρχική PFC", "Τουρνουά", "Ζωντανά σκορ", "Κατάταξη παικτών", "Προπόνηση", "Εγκαταστάσεις", "Κατάλογος επιχειρήσεων"),
    "th": ("หน้าหลัก PFC", "การแข่งขัน", "คะแนนสด", "อันดับผู้เล่น", "การฝึกซ้อม", "สนามกีฬา", "สารบบธุรกิจ"),
}
ROUTE_ORDER = ("home", "tournament_list", "live_scores_list", "player_leaderboard",
               "practice:practice_home", "court_complex_list", "community:business_directory")


def doc_path(lang, topic="overview"):
    if topic == "overview":
        return reverse("pfc_public_docs", kwargs={"lang": lang})
    return reverse("pfc_public_docs_topic", kwargs={"lang": lang, "topic": topic})


def doc_url(lang, topic="overview"):
    return ORIGIN + doc_path(lang, topic)


@require_safe
def docs_root(request):
    return redirect("pfc_public_docs", lang="en", permanent=True)


@require_safe
def documentation(request, lang, topic="overview"):
    if lang not in LANGUAGES or topic not in TOPICS:
        raise Http404
    # The overview has exactly one canonical address per language.
    if topic == "overview" and request.path_info.endswith("/overview/"):
        return redirect("pfc_public_docs", lang=lang, permanent=True)

    locale = CONTENT[lang]
    page = locale["pages"][topic]
    canonical = doc_url(lang, topic)
    alternates = [
        {"code": code, "name": CONTENT[code]["name"], "path": doc_path(code, topic),
         "url": doc_url(code, topic)}
        for code in LANGUAGES
    ]
    navigation = [
        {"title": locale["pages"][key]["title"],
         "description": locale["pages"][key]["description"],
         "path": doc_path(lang, key), "active": key == topic}
        for key in TOPICS
    ]
    labels = dict(zip(ROUTE_ORDER, APP_LABELS[lang]))
    app_links = [{"url": reverse(name), "name": labels[name]} for name in APP_ROUTES.get(topic, ())]
    if topic == "ai":
        app_links.append({"url": UMP, "name": "petA UMP · ChatGPT"})
    if topic == "development":
        app_links.append({"url": REPOSITORY + "/commits/main/", "name": locale["source"]})

    entity = {
        "@type": "SoftwareApplication",
        "@id": ORIGIN + "/#pfc",
        "name": "PFC",
        "alternateName": "Petanque Platform",
        "url": ORIGIN + "/",
        "applicationCategory": "SportsApplication",
        "description": locale["pages"]["overview"]["description"],
        "operatingSystem": "Web",
        "creator": {"@type": "Organization", "name": "PetA (ΠΕΤΑ)"},
    }
    schema = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "@id": canonical + "#page",
        "url": canonical,
        "name": page["title"],
        "description": page["description"],
        "inLanguage": lang,
        "dateModified": REVIEWED,
        "mainEntity": entity,
    }
    # JSON serialization plus escaping script delimiters; all inputs are reviewed
    # bundled content, never request parameters, database values or user input.
    schema_json = (json.dumps(schema, ensure_ascii=False)
                   .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))

    # No RequestContext: the standalone documentation does not load the
    # application authentication context, player information or UI translations.
    html = render_to_string("pfc_core/public_docs.html", {
        "lang": lang, "locale": locale, "page": page, "topic": topic,
        "canonical": canonical, "alternates": alternates, "navigation": navigation,
        "default_url": doc_url("en", topic), "schema_json": schema_json,
        "reviewed": REVIEWED, "app_links": app_links,
        "overview_path": doc_path(lang), "is_overview": topic == "overview",
    })
    response = HttpResponse(html, content_type="text/html; charset=utf-8")
    response["Content-Language"] = lang
    return response


@require_safe
def sitemap(request):
    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    root = ET.Element("urlset", xmlns=ns)
    home = ET.SubElement(root, "url")
    ET.SubElement(home, "loc").text = ORIGIN + "/"
    for lang in LANGUAGES:
        for topic in TOPICS:
            item = ET.SubElement(root, "url")
            ET.SubElement(item, "loc").text = doc_url(lang, topic)
            ET.SubElement(item, "lastmod").text = REVIEWED
    return HttpResponse(ET.tostring(root, encoding="utf-8", xml_declaration=True),
                        content_type="application/xml; charset=utf-8")


@require_safe
def robots(request):
    # Existing app permissions remain authoritative. Do not turn private
    # documentation or account routes into public resources.
    return HttpResponse("User-agent: *\nDisallow:\nSitemap: " + ORIGIN + "/sitemap.xml\n",
                        content_type="text/plain; charset=utf-8")


@require_safe
def llms(request):
    en = CONTENT["en"]["pages"]
    lines = ["# PFC (Petanque Platform)", "", "> " + en["overview"]["description"], "",
             *en["overview"]["paragraphs"][:3], "",
             "Public documentation; implemented capabilities and future directions are distinguished.",
             "Reviewed: " + REVIEWED, "", "## Documentation", ""]
    lines += [f"- [{en[key]['title']}]({doc_url('en', key)}): {en[key]['description']}" for key in TOPICS]
    lines += ["", "## Other documentation languages", ""]
    lines += [f"- [{CONTENT[code]['name']}]({doc_url(code)})" for code in LANGUAGES if code != "en"]
    lines += ["", f"- [Full English documentation]({ORIGIN}/llms-full.txt)",
              f"- [Public development history]({REPOSITORY}/commits/main/)", ""]
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")


@require_safe
def llms_full(request):
    pages = CONTENT["en"]["pages"]
    lines = ["# PFC (Petanque Platform) — public documentation", "", "Reviewed: " + REVIEWED, ""]
    for key in TOPICS:
        page = pages[key]
        lines.extend(["## " + page["title"], "", "Source: " + doc_url("en", key), "",
                      page["description"], "", *[p + "\n" for p in page["paragraphs"]], ""])
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")
