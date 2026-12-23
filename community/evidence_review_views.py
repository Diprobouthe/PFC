from django import forms
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import get_language
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_GET
from invites.views import _get_current_player
from .business_views import _published_businesses
from .models import EvidenceBusinessReview, EvidenceReviewRollout
from .partner_views import _access
from .partner_access import owner_matches
from .review_integration import business_questionnaire, verified_visit
from .review_questionnaires import evaluate
from .review_storage import submit_review
from .review_readout import business_readout


def enabled():
    value = EvidenceReviewRollout.objects.filter(pk=1).values_list("enabled", flat=True).first()
    return getattr(settings, "EVIDENCE_BUSINESS_REVIEWS_ENABLED", False) if value is None else value


def greek():
    return (get_language() or "").startswith("el")


class ReviewForm(forms.Form):
    def __init__(self, questions, *args, **kwargs):
        super().__init__(*args, **kwargs)
        labels = ("Ναι", "Όχι", "Δεν γνωρίζω", "Δεν πρόσεξα") if greek() else (
            "Yes", "No", "Don't know", "Didn't notice")
        for q in questions:
            self.fields[q.key] = forms.ChoiceField(label=q.el if greek() else q.en,
                choices=list(zip(("yes", "no", "unknown", "not_noticed"), labels)),
                widget=forms.RadioSelect)
        self.fields["personal_score"] = forms.TypedChoiceField(
            label="Η δική σας συνολική εκτίμηση" if greek() else "Your overall estimate",
            choices=[("", "—")] + [(str(i/2), str(i/2)) for i in range(2, 11)],
            coerce=float)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def review(request, business_id):
    if not enabled():
        raise Http404
    b = get_object_or_404(_published_businesses(), pk=business_id)
    p = _get_current_player(request)
    if not p:
        raise PermissionDenied
    try:
        questions = business_questionnaire(b)
    except ValueError:
        raise Http404
    own = EvidenceBusinessReview.objects.filter(sponsor=b, player=p).first()
    form = None
    assessment = None
    if own:
        try:
            assessment = evaluate([own.category_key], own.answers, own.personal_score)
        except ValueError:
            pass
    elif verified_visit(b, p):
        form = ReviewForm(questions, request.POST if request.method == "POST" else None)
        if request.method == "POST" and form.is_valid():
            try:
                submit_review(business=b, player=p,
                    answers={q.key: form.cleaned_data[q.key] for q in questions},
                    personal_score=form.cleaned_data["personal_score"])
            except ValueError:
                form.add_error(None, "Η αξιολόγηση δεν αποθηκεύτηκε." if greek() else "Review not saved.")
            else:
                return redirect("community:evidence_review", business_id=b.pk)
    elif request.method == "POST":
        raise PermissionDenied
    return render(request, "community/evidence_review.html", {
        "business": b, "form": form, "own": own, "assessment": assessment, "el": greek()})


@never_cache
@csrf_protect
@require_http_methods(['GET', 'POST'])
def owner_reviews(request, link_id):
    if not enabled():
        raise Http404
    access = _access(link_id)
    if not owner_matches(request.session, access):
        raise Http404
    rows = EvidenceBusinessReview.objects.filter(sponsor=access.sponsor).order_by("-created_at")
    if request.method == "POST":
        from django.utils import timezone
        from .models import SponsorAccess
        from django.db import transaction
        with transaction.atomic():
            locked = SponsorAccess.objects.select_for_update().get(pk=access.pk)
            if not owner_matches(request.session, locked):
                raise Http404
            locked.owner_reviews_seen_at = timezone.now()
            locked.save(update_fields=["owner_reviews_seen_at"])
        return redirect("community:evidence_owner", link_id=link_id)
    from django.core.paginator import Paginator
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    items = []
    for row in page:
        try:
            a = evaluate([row.category_key], row.answers, row.personal_score)
            from .review_questionnaires import questionnaire
            items.append({"score": a.score, "answers": [
                (q.el if greek() else q.en, row.answers[q.key]) for q in questionnaire([row.category_key])]})
        except (ValueError, KeyError):
            continue
    return render(request, "community/evidence_owner.html", {
        "business": access.sponsor, "items": items, "page": page, "el": greek()})
