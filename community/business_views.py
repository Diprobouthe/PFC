"""Public business discovery and the member-only discount catalogue."""
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.views.decorators.http import require_POST
from pfc_core.nearby_views import discovery_response
from pfc_core.directory import directory_context
from django.db.models import Avg, Count, Q
from django.utils import timezone
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods

from invites.views import _get_current_player
from pfc_core.place_ratings import PLACE_STAR_CHOICES

from . import discount_rollout, business_presence
from .discount_services import redeemable_discount_offers
from .market_views import offer_rows
from .models import BusinessLiveStatus, BusinessRating, Sponsor, BusinessCategory, SponsorAccess
from .task_views import _pilot_player


def _published_businesses():
    return Sponsor.objects.filter(
        Q(is_active=True, pick_expires_at__isnull=True) | Q(is_active=False, pick_expires_at__gt=timezone.now()),
        discoverable=True,
        latitude__range=(-90, 90),
        longitude__range=(-180, 180),
    ).exclude(public_address="").order_by("name", "pk")


BUSINESS_DISCOVERY_RADII = (1, 3, 5, 10, 25)


@never_cache
@require_POST
def nearby_businesses_search(request):
    def decorate(rows):
        for row in rows:
            row["address"] = row.pop("public_address")
            if row.pop("pick_expires_at", None):
                row["is_pick"] = True
            row["detail_url"] = reverse("community:business_detail", args=[row["id"]])

    return discovery_response(request, _published_businesses(), BUSINESS_DISCOVERY_RADII,
                              decorate, fields=("public_address", "pick_expires_at"))


@require_GET
def business_directory(request):
    category = request.GET.get("business_category", "")
    businesses = _published_businesses()
    if category in BusinessCategory.Key.values:
        businesses = businesses.filter(categories__key=category)
    context = directory_context(
        request, businesses.only("id", "name", "public_address", "pick_expires_at"),
        search_fields=("name", "public_address"),
        page_size=50,
    )
    from django.conf import settings
    context.update(business_categories=BusinessCategory.Key.choices, business_category=category,
                   partner_applications_enabled=bool(getattr(settings, "PFC_PARTNER_TERMS_VERSION", "")))
    return render(request, "community/business_directory.html", context)


@require_GET
def nearby_businesses(request):
    return render(request, "community/nearby_businesses.html", {
        "nearby_search_url": reverse("community:nearby_businesses_search"),
        "auto_locate": request.GET.get("locate") == "1",
        "nearby_title": _("Find a business near me"),
        "nearby_intro": _("Discover businesses and PFC Picks near your current location."),
        "nearby_icon": "fa-store",
        "nearby_unavailable": _("Location is unavailable. Try again or browse all businesses."),
        "nearby_empty": _("No businesses within this radius."),
        "nearby_none": _("No businesses have been published yet."),
        "nearby_nearest": _("Nearest business outside your radius"),
        "nearby_radii": BUSINESS_DISCOVERY_RADII,
        "nearby_default_radius": 5,
    })


class BusinessRatingForm(forms.ModelForm):
    stars = forms.TypedChoiceField(
        label=gettext_lazy("Rating"), coerce=float,
        choices=[("", "—"), *((value, f"{value:g} / 5") for value, _ in PLACE_STAR_CHOICES)],
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    class Meta:
        model = BusinessRating
        fields = ("stars", "comment")
        labels = {"comment": gettext_lazy("Comment (optional)")}
        widgets = {"comment": forms.Textarea(attrs={"class": "form-control", "rows": 3})}


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def business_detail(request, business_id):
    business = get_object_or_404(_published_businesses(), pk=business_id)
    if business.pick_expires_at:
        if request.method != "GET":
            raise PermissionDenied
        destination = urlencode({"api": 1, "destination": f"{business.latitude},{business.longitude}"})
        return render(request, "community/business_pick.html", {
            "business": business, "directions_url": f"https://www.google.com/maps/dir/?{destination}",
        })
    try:
        offer_player = _pilot_player(request)
    except Http404:
        offer_player = None

    player = offer_player or _get_current_player(request)
    can_rate = player is not None and business.discount_uses.filter(
        privilege__player=player, redeemed_at__isnull=False,
    ).exists()

    from .evidence_review_views import enabled, greek
    from .review_readout import business_readout
    evidence_enabled = enabled()
    if evidence_enabled and request.method == 'POST':
        raise PermissionDenied
    rating_form = None
    status = 200
    if request.method == "POST":
        if not can_rate:
            raise PermissionDenied
        rating_form = BusinessRatingForm(request.POST)
        if rating_form.is_valid():
            BusinessRating.objects.update_or_create(
                sponsor=business, player=player, defaults=rating_form.cleaned_data,
            )
            messages.success(request, _("Your rating was saved."))
            return redirect("community:business_detail", business_id=business.pk)
        status = 400
    elif can_rate and not evidence_enabled:
        own_rating = business.ratings.filter(player=player).first()
        rating_form = BusinessRatingForm(instance=own_rating)

    rows = []
    if offer_player is not None:
        rollout = discount_rollout.state()
        if discount_rollout.allowed(rollout, player_id=offer_player.pk, sponsor_id=business.pk):
            rows = offer_rows(redeemable_discount_offers(rollout=rollout).filter(sponsor=business))

    destination = urlencode({
        "api": 1,
        "destination": f"{business.latitude},{business.longitude}",
    })
    summary = {'rating_count': 0, 'average_rating': 0} if evidence_enabled else business.ratings.aggregate(average_rating=Avg("stars", default=0), rating_count=Count("pk"))
    return render(request, "community/business_detail.html", {
        "business": business,
        "live_report": BusinessLiveStatus.current_for(business),
        "live_presence": business_presence.public_context(business, _get_current_player(request)),
        "can_message_business": bool(player and business.messaging_representative_id and
            player.pk != business.messaging_representative_id and
            SponsorAccess.objects.filter(sponsor=business).exclude(pin_hash="").exists()),
        "directions_url": f"https://www.google.com/maps/dir/?{destination}",
        "rows": rows,
        "can_view_offers": offer_player is not None,
        "rating_form": rating_form,
        "evidence_enabled": evidence_enabled,
        "evidence_el": greek(),
        "evidence": business_readout(business) if evidence_enabled else None,
        "evidence_player": bool(player),
        "recent_reviews": business.ratings.exclude(comment="")[:5],
        **summary,
    }, status=status)
