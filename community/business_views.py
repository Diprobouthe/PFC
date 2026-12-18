"""Public business discovery and the member-only discount catalogue."""
from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from . import discount_rollout
from .discount_services import redeemable_discount_offers
from .market_views import offer_rows
from .models import Sponsor
from .task_views import _pilot_player


def _published_businesses():
    return Sponsor.objects.filter(
        is_active=True,
        discoverable=True,
        latitude__range=(-90, 90),
        longitude__range=(-180, 180),
    ).exclude(public_address="").order_by("name", "pk")


@require_GET
def nearby_businesses(request):
    businesses = [{
        "id": business.pk,
        "name": business.name,
        "address": business.public_address,
        "latitude": float(business.latitude),
        "longitude": float(business.longitude),
        "detail_url": reverse("community:business_detail", args=[business.pk]),
    } for business in _published_businesses()]
    return render(request, "community/nearby_businesses.html", {
        "nearby_venues": businesses,
        "auto_locate": request.GET.get("locate") == "1",
        "nearby_title": _("Find a business near me"),
        "nearby_intro": _("Discover PFC partner businesses near your current location."),
        "nearby_icon": "fa-store",
        "nearby_unavailable": _("Location is unavailable. Try again or browse all businesses."),
        "nearby_empty": _("No partner businesses within this radius."),
        "nearby_none": _("No partner businesses have been published yet."),
        "nearby_nearest": _("Nearest partner business outside your radius"),
        "nearby_radii": (1, 3, 5, 10, 25),
        "nearby_default_radius": 5,
    })


@never_cache
@require_GET
def business_detail(request, business_id):
    business = get_object_or_404(_published_businesses(), pk=business_id)
    try:
        player = _pilot_player(request)
    except Http404:
        player = None

    rows = []
    if player is not None:
        rollout = discount_rollout.state()
        if discount_rollout.allowed(rollout, player_id=player.pk, sponsor_id=business.pk):
            rows = offer_rows(redeemable_discount_offers(rollout=rollout).filter(sponsor=business))

    destination = urlencode({
        "api": 1,
        "destination": f"{business.latitude},{business.longitude}",
    })
    return render(request, "community/business_detail.html", {
        "business": business,
        "directions_url": f"https://www.google.com/maps/dir/?{destination}",
        "rows": rows,
        "can_view_offers": player is not None,
    })
