"""Organize only the entries Django Admin has already authorized."""
from django import template
from django.contrib import admin

register = template.Library()

GROUPS = (
    ("Tournaments & matches", ("tournaments", "simple_creator", "matches", "signin", "simple_tournaments")),
    ("Venues & courts", ("courts",)),
    ("Players & community", ("teams", "friendly_games", "billboard", "invites")),
    ("Community Benefits & Market", ("community",)),
    ("Training & ratings", ("practice", "shooting", "leaderboards", "cert_ratings")),
    ("Accounts & system", ("auth", "player_auth", "pfc_events")),
)


@register.simple_tag
def control_center_groups(app_list):
    remaining = {app["app_label"]: app for app in app_list}
    groups = []
    for title, labels in GROUPS:
        apps = [remaining.pop(label) for label in labels if label in remaining]
        if apps:
            groups.append({"title": title, "apps": apps})
    if remaining:
        groups.append({"title": "Other administration", "apps": list(remaining.values())})
    return groups


@register.simple_tag(takes_context=True)
def control_center_search_targets(context, app_list):
    """Offer record search only for visible, searchable native changelists."""
    registry = {
        (model._meta.app_label, model._meta.object_name): model
        for model in admin.site._registry
    }
    targets = []
    for app in app_list:
        for entry in app["models"]:
            if not entry.get("admin_url"):
                continue
            model = registry.get((app["app_label"], entry["object_name"]))
            if model is not None and admin.site.get_model_admin(model).get_search_fields(context["request"]):
                targets.append({"label": f'{app["name"]} / {entry["name"]}', "url": entry["admin_url"]})
    return targets
