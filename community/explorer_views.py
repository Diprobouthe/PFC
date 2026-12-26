"""Member-only discovery; proposals are not public reviews."""
from django import forms
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q, Exists, OuterRef
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from invites.views import _get_current_player
from pfc_core.geography import _ranked_candidates
from .business_views import _published_businesses
from .models import Sponsor, PlaceDiscovery, BusinessCategory
from .review_questionnaires import QUESTIONNAIRES, VERSION
from .evidence_review_views import ReviewForm, greek

RADIUS = 150


def candidates(player, lat, lon):
    proposed = PlaceDiscovery.objects.filter(sponsor_id=OuterRef("pk"), proposed_at__isnull=False)
    own = PlaceDiscovery.objects.filter(sponsor_id=OuterRef("pk"), player=player)
    qs = Sponsor.objects.annotate(has_proposal=Exists(proposed), own_discovery=Exists(own)).filter(
        Q(pk__in=_published_businesses().values("pk")) |
        Q(is_active=False, discoverable=False, pick_expires_at__isnull=True,
          presence_enabled=False, corporate_discount_enabled=False,
          messaging_representative__isnull=True, partner_access__isnull=True)
        & (Q(has_proposal=True) | Q(own_discovery=True)))
    ids = [row['id'] for row in _ranked_candidates(qs, lat, lon, RADIUS, ())[:50]]
    by_id = Sponsor.objects.in_bulk(ids)
    return [by_id[pk] for pk in ids if pk in by_id]


class LocationForm(forms.Form):
    latitude = forms.DecimalField(min_value=-90, max_value=90, max_digits=9, decimal_places=6, widget=forms.HiddenInput)
    longitude = forms.DecimalField(min_value=-180, max_value=180, max_digits=9, decimal_places=6, widget=forms.HiddenInput)
    accuracy = forms.FloatField(min_value=0, max_value=100, widget=forms.HiddenInput)


class PlaceForm(forms.Form):
    place = forms.ChoiceField(required=False)
    name = forms.CharField(max_length=200, required=False)
    address = forms.CharField(max_length=250, required=False)
    category = forms.ChoiceField(choices=BusinessCategory.Key.choices)
    propose = forms.BooleanField(required=False)

    def __init__(self, rows, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["place"].choices = [("", "New place")] + [(str(b.pk), f"{b.name} — {b.public_address}" if b.public_address else b.name) for b in rows]

    def clean(self):
        data = super().clean()
        if not data.get("place") and not data.get("name"):
            self.add_error("name", "Enter a place name.")
        return data


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def discover(request):
    player = _get_current_player(request)
    if not player:
        raise PermissionDenied
    ctx = {"el": greek(), "stage": "location"}
    if request.method == "GET":
        return render(request, "community/explorer.html", ctx)
    location = LocationForm(request.POST)
    if not location.is_valid():
        ctx["error"] = "Location unavailable or insufficient accuracy."
        return render(request, "community/explorer.html", ctx, status=400)
    lat, lon = (float(location.cleaned_data[k]) for k in ("latitude", "longitude"))
    rows = candidates(player, lat, lon)
    ctx.update(location=location, stage="place")
    action = request.POST.get("action")
    form = PlaceForm(rows, request.POST if action in ("questions", "save") else None)
    ctx["place_form"] = form
    if action not in ("questions", "save") or not form.is_valid():
        return render(request, "community/explorer.html", ctx)
    data = form.cleaned_data
    selected = next((b for b in rows if str(b.pk) == data["place"]), None)
    category = data["category"]
    if selected and not selected.categories.filter(key=category).exists():
        form.add_error("category", "Choose an existing category of this place.")
        return render(request, "community/explorer.html", ctx)
    questions = QUESTIONNAIRES[category]
    review = ReviewForm(questions, request.POST if action == "save" else None)
    review.fields.pop("personal_score")
    ctx.update(stage="questions", review=review)
    if action != "save" or not review.is_valid():
        return render(request, "community/explorer.html", ctx)
    answers = {q.key: review.cleaned_data[q.key] for q in questions}
    if not any(a == "yes" for a in answers.values()):
        review.add_error(None, "At least one positive observation is required.")
        return render(request, "community/explorer.html", ctx)
    try:
        with transaction.atomic():
            if selected:
                sponsor = Sponsor.objects.select_for_update().get(pk=selected.pk)
                if not any(b.pk == sponsor.pk for b in candidates(player, lat, lon)):
                    raise PermissionDenied
            else:
                sponsor = Sponsor(name=data["name"], public_address=data["address"],
                    latitude=location.cleaned_data["latitude"], longitude=location.cleaned_data["longitude"],
                    is_active=False, discoverable=False)
                sponsor.full_clean(validate_unique=False)
                sponsor.save()
                sponsor.categories.add(BusinessCategory.objects.get_or_create(key=category)[0])
            discovery, _ = PlaceDiscovery.objects.get_or_create(sponsor=sponsor, player=player)
            discovery.saved = True
            if data["propose"] and discovery.proposed_at is None:
                discovery.proposed_at = timezone.now()
            if data['propose'] or discovery.proposed_at is None:
                discovery.category_key = category
                discovery.questionnaire_version = VERSION
                discovery.answers = answers
            discovery.save()
    except IntegrityError:
        ctx.update(stage="place", error="Unable to save this place. Try selecting an existing place or contact PFC.")
        return render(request, "community/explorer.html", ctx, status=400)
    return render(request, "community/explorer.html", {"el": greek(), "stage": "done"})


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def collection(request):
    player = _get_current_player(request)
    if not player:
        raise PermissionDenied
    own = PlaceDiscovery.objects.filter(player=player, saved=True)
    if request.method == "POST":
        action = request.POST.get("action")
        if action not in ("remove", "propose"):
            raise PermissionDenied
        with transaction.atomic():
            item = get_object_or_404(own.select_for_update(), pk=request.POST.get("discovery"))
            if action == "remove":
                item.saved = False
                item.save(update_fields=["saved"])
            elif item.proposed_at is None:
                questions = QUESTIONNAIRES.get(item.category_key, ())
                if (not questions or item.questionnaire_version != VERSION
                    or not isinstance(item.answers, dict)
                    or set(item.answers) != {q.key for q in questions}
                    or not all(a in ("yes", "no", "unknown", "not_noticed") for a in item.answers.values())
                    or not any(a == "yes" for a in item.answers.values())):
                    return render(request, "community/explorer_collection.html",
                        {"el": greek(), "items": own.select_related("sponsor"), "invalid": True}, status=400)
                item.proposed_at = timezone.now()
                item.save(update_fields=["proposed_at"])
        return redirect("community:explorer_collection")
    return render(request, "community/explorer_collection.html",
        {"el": greek(), "items": own.select_related("sponsor").order_by("-created_at")})
