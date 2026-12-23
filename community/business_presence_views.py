"""PIN-scoped business desk and player-owned presence privacy controls."""
import json

from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST

from invites.views import _get_current_player
from . import business_presence as presence
from .business_views import _published_businesses
from .partner_access import owner_matches, session_matches
from .partner_views import _access
from .services import EconomyError


@never_cache
@require_GET
def desk(request, link_id):
    access = _access(link_id)
    if not session_matches(request.session, access):
        return redirect("community:partner", link_id=link_id)
    if not presence.enabled(access.sponsor):
        raise Http404
    owner = owner_matches(request.session, access)
    advanced_owner = owner and access.sponsor.has_advanced
    return render(request, "community/business_presence_desk.html", {
        "sponsor": access.sponsor, "link_id": link_id,
        "preview_url": reverse("community:partner_presence_preview", args=[link_id]),
        "confirm_url": reverse("community:partner_presence_confirm", args=[link_id]),
        "owner": owner, "advanced_owner": advanced_owner,
        "stats": presence.aggregate_stats(access.sponsor) if advanced_owner else [],
        "advanced_stats": presence.advanced_stats(access.sponsor) if advanced_owner else None,
    })


@never_cache
@csrf_protect
@require_POST
def preview(request, link_id):
    access = _access(link_id)
    if not session_matches(request.session, access):
        return JsonResponse({"ok": False, "error": _("Sign in again.")}, status=403)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError
        name, confirmation = presence.preview(access, payload.get("token"))
    except (ValueError, UnicodeDecodeError, EconomyError):
        return JsonResponse({"ok": False, "error": _("Invalid or unavailable Player QR.")}, status=400)
    return JsonResponse({"ok": True, "player_name": name, "confirmation": confirmation})


@never_cache
@csrf_protect
@sensitive_post_parameters("confirmation", "latitude", "longitude")
@require_POST
def confirm(request, link_id):
    access = _access(link_id)
    if not session_matches(request.session, access):
        return redirect("community:partner", link_id=link_id)
    try:
        presence.confirm(access, request.POST.get("confirmation"), request.POST.get("latitude"),
                         request.POST.get("longitude"))
    except EconomyError:
        messages.error(request, _("Check-in failed. Check location and scan again."))
    else:
        messages.success(request, _("Presence recorded. The usual daily CB limit applies."))
    return redirect("community:partner_presence", link_id=link_id)


@never_cache
@csrf_protect
@require_POST
def own_presence(request, business_id):
    business = get_object_or_404(_published_businesses(), pk=business_id)
    player = _get_current_player(request)
    if not player or not presence.enabled(business):
        raise Http404
    try:
        action = request.POST.get("action")
        if action in ("plan", "plus30"):
            presence.plan_visit(business, player, mode="manual" if action == "plan" else "plus30",
                date_value=request.POST.get("date"), time_value=request.POST.get("time"),
                anonymous=request.POST.get("named") != "1")
            messages.success(request, _("Visit planned. Confirm your arrival using Home or your Player QR."))
        elif action == "cancel_plan":
            presence.cancel_visit(business, player)
        else:
            presence.change_own_presence(business, player, action)
    except EconomyError:
        messages.error(request, _("Unable to update presence or arrival time. Please try again."))
    return redirect("community:business_detail", business_id=business.pk)


@never_cache
@require_GET
def usage(request, business_id):
    # The former public analytics URL must never disclose visitor counts.
    raise Http404


@never_cache
@require_GET
def owner_usage(request, link_id):
    access = _access(link_id)
    if not (owner_matches(request.session, access) and access.sponsor.has_advanced
            and presence.enabled(access.sponsor)):
        raise Http404
    return JsonResponse(presence.public_usage(access.sponsor))
