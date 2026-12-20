from datetime import timedelta
from urllib.parse import quote, urlencode

from django.conf import settings

from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.db.models import Q, Count
from django.shortcuts import render, get_object_or_404, redirect
from django.utils import timezone
from django.utils.translation import gettext as _
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from pfc_core.nearby_views import discovery_response
from pfc_core.directory import directory_context
from .directory import prepare_court_cards

from .models import Court, CourtComplex
from .utils import get_court_complex_for_court
from matches.models import Match

def is_staff(user):
    return user.is_staff

def court_list(request):
    """Keep the legacy URL compatible; public browsing is venue-first."""
    return redirect('court_complex_list')


def court_detail(request, court_id):
    """Old court links open the corresponding inline venue details."""
    from django.urls import reverse
    court = get_object_or_404(Court, id=court_id)
    complexes = list(CourtComplex.objects.filter(courts=court).order_by('name', 'pk')[:2])
    if len(complexes) == 1:
        return redirect(reverse('court_complex_detail', args=[complexes[0].pk]) + f'?court={court.pk}#court-{court.pk}')
    # Preserve access for unassigned courts and ambiguous memberships.
    return render(request, 'courts/court_detail.html', {
        'court': court,
        'court_complex': complexes[0] if complexes else None,
        'court_complexes': CourtComplex.objects.filter(courts=court).order_by('name', 'pk'),
    })

def find_available_courts(match):
    """Show only free Courts in the same scope as the lifecycle allocator."""
    from matches.lifecycle import LIVE_COURT_STATUSES, eligible_court_ids

    return Court.objects.filter(
        pk__in=eligible_court_ids(match), is_available=True
    ).exclude(
        pk__in=Match.objects.filter(status__in=LIVE_COURT_STATUSES, court__isnull=False)
        .exclude(pk=match.pk).values("court_id")
    )


@user_passes_test(is_staff)
def assign_court(request, match_id):
    """Staff Court assignment through the same guarded Match lifecycle."""
    match = get_object_or_404(Match, id=match_id)

    # Find available courts to present as options
    available_courts = find_available_courts(match)

    if request.method == 'POST':
        court_id = request.POST.get('court_id')
        if court_id:
            try:
                from matches.lifecycle import MatchLifecycleError, assign_staff_court_and_activate

                outcome = assign_staff_court_and_activate(match.id, int(court_id))
                if outcome.activated:
                    messages.success(request, f"Match {match.id} activated on the selected Court.")
                    return redirect('admin:matches_match_changelist')
                messages.warning(request, "The selected Court could not be claimed for this Match.")
            except (Court.DoesNotExist, ValueError):
                messages.error(request, "Selected court not found.")
            except MatchLifecycleError as exc:
                messages.error(request, str(exc))
        else:
            messages.warning(request, "No court was selected.")

    # Render the assignment form
    return render(request, 'courts/assign_court.html', { # Assuming 'courts/assign_court.html' exists/is correct
        'match': match,
        'available_courts': available_courts
    })

def auto_assign_court(match):
    """Deprecated compatibility wrapper for the centralized allocator."""
    from matches.utils import auto_assign_court as lifecycle_auto_assign_court

    return lifecycle_auto_assign_court(match)



# CourtComplex Views
from .models import CourtComplex, CourtComplexRating, CourtComplexPhoto
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
import json

def court_complex_list(request):
    """List court complexes, preserving legacy and virtual venue visibility."""
    context = directory_context(
        request,
        CourtComplex.objects.filter(Q(operational_enabled=True) | Q(discoverable=True)).only(
            "id", "name", "description", "public_accessibility", "operational_enabled"),
        search_fields=("name", "description"),
        page_size=12,
    )
    complexes = context["page_obj"].object_list
    prepare_court_cards(complexes)
    context["complexes"] = complexes
    return render(request, 'courts/court_complex_list.html', context)

COURT_DISCOVERY_RADII = (5, 10, 25, 50, 100)


@never_cache
@require_POST
def nearby_courts_search(request):
    def decorate(rows):
        counts = dict(CourtComplex.objects.filter(
            pk__in=[row["id"] for row in rows],
        ).order_by().annotate(court_count=Count("courts", distinct=True))
            .values_list("pk", "court_count"))
        for row in rows:
            row["courts"] = counts.get(row["id"], 0)
            row["detail_url"] = reverse("court_complex_detail", args=[row["id"]])

    return discovery_response(request, CourtComplex.objects.filter(discoverable=True),
                              COURT_DISCOVERY_RADII, decorate)


def nearby_courts(request):
    """Render a lightweight discovery shell; results are requested by area."""
    return render(request, "courts/nearby_courts.html", {
        "nearby_title": _("Find courts near me"),
        "nearby_intro": _("Discover registered pétanque venues near your current location."),
        "nearby_icon": "fa-map-marker-alt",
        "nearby_unavailable": _("Location is unavailable. Try again or browse all courts."),
        "nearby_empty": _("No registered courts within this radius."),
        "nearby_none": _("No public courts are registered yet."),
        "nearby_nearest": _("Nearest registered venue outside your radius"),
        "nearby_count_label": _("Registered playing areas"),
        "nearby_radii": COURT_DISCOVERY_RADII,
        "nearby_default_radius": 25,
        "nearby_search_url": reverse("nearby_courts_search"),
        "auto_locate": request.GET.get("locate") == "1",
    })


def _current_billboard_presence_for_complex(court_complex):
    """Return the current, deduplicated Billboard presence for one venue.

    This is a read-only Court Complex presentation helper.  It applies the
    existing Billboard current-presence windows to the canonical
    ``BillboardEntry`` source without creating or changing any presence data.
    """
    from billboard.presence_query import current_court_presence

    candidates = current_court_presence(court_complex)

    present = []
    seen_codenames = set()
    for entry in candidates:
        codename = (entry.codename or '').upper()
        if codename and codename in seen_codenames:
            continue
        if codename:
            seen_codenames.add(codename)
        present.append(entry)
    return present


def _live_venue_context(court_complex):
    """Build presentation-only live data for a physical Court Complex."""
    if not court_complex.allows_physical_operation():
        return {
            'is_physical': False,
            'now_here': [],
            'going': [],
            'available_friendly_codenames': set(),
            'community_report': None,
        }

    from billboard.community_presence import CommunityPresenceReport
    from billboard.models import BillboardEntry
    from courts.timezone_utils import get_court_local_now
    from friendly_games.views import _eligible_friendly_court_players

    now_here = _current_billboard_presence_for_complex(court_complex)
    today = get_court_local_now(court_complex).date()
    going = list(
        BillboardEntry.objects.filter(
            court_complex=court_complex,
            action_type='GOING_TO_COURTS',
            is_active=True,
            going_status=BillboardEntry.GOING_STATUS_ACTIVE,
        )
        .filter(Q(scheduled_date__isnull=True) | Q(scheduled_date__gte=today))
        .order_by('arrival_at', 'created_at')
    )
    available_friendly_codenames = {
        player.codename_profile.codename.upper()
        for player in _eligible_friendly_court_players(court_complex)
        if getattr(player, 'codename_profile', None)
    }
    for entry in now_here:
        entry.is_available_for_friendly = (
            (entry.codename or '').upper() in available_friendly_codenames
        )

    return {
        'is_physical': True,
        'now_here': now_here,
        'going': going,
        'available_friendly_codenames': available_friendly_codenames,
        'community_report': CommunityPresenceReport.get_active_for_court(court_complex),
    }


def court_complex_detail(request, complex_id):
    """Detailed view of a court complex with read-only, per-venue live context."""
    complex_obj = get_object_or_404(CourtComplex.objects.filter(Q(operational_enabled=True) | Q(discoverable=True)), id=complex_id)
    ratings = complex_obj.ratings.all()
    photos = complex_obj.photos.all()[:4]  # Limit to 4 photos
    courts = complex_obj.courts.all()
    live_venue = _live_venue_context(complex_obj)

    contact_query = urlencode({
        "subject": f"PFC venue enquiry #{complex_obj.pk}",
        "body": f"Court Complex: {complex_obj.name}\r\nPFC ID: {complex_obj.pk}\r\n\r\n",
    }, quote_via=quote)

    return render(request, 'courts/court_complex_detail.html', {
        'complex': complex_obj,
        'ratings': ratings,
        'photos': photos,
        'courts': courts,
        'expanded_court_id': request.GET.get('court', ''),
        'venue_contact_url': f"mailto:{settings.PFC_VENUE_CONTACT_EMAIL}?{contact_query}",
        'average_rating': complex_obj.average_rating(),
        'rating_count': complex_obj.rating_count(),
        'live_venue': live_venue,
    })

@require_POST
def submit_rating(request, complex_id):
    """Submit a rating for a court complex — player identity resolved from logged-in user"""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'You must be logged in to submit a rating.'}, status=401)

    complex_obj = get_object_or_404(CourtComplex.objects.filter(Q(operational_enabled=True) | Q(discoverable=True)), id=complex_id)

    # Resolve codename from the session — never accept it from the client
    codename = request.session.get('player_codename', '').strip().upper()
    if not codename:
        return JsonResponse({'error': 'Your player session could not be identified. Please log in again or set your player profile.'}, status=400)

    try:
        data = json.loads(request.body)
        stars = float(data.get('stars', 0))
        comment = data.get('comment', '').strip()

        if not (0.5 <= stars <= 5.0):
            return JsonResponse({'error': 'Rating must be between 0.5 and 5.0'}, status=400)

        # Update or create rating (one per player per complex)
        rating, created = CourtComplexRating.objects.update_or_create(
            court_complex=complex_obj,
            codename=codename,
            defaults={
                'stars': stars,
                'comment': comment
            }
        )

        return JsonResponse({
            'success': True,
            'message': 'Rating submitted successfully',
            'average_rating': complex_obj.average_rating(),
            'rating_count': complex_obj.rating_count(),
        })

    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid data'}, status=400)
    except Exception:
        return JsonResponse({'error': 'An error occurred'}, status=500)
