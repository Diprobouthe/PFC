from django import forms
from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from pfc_core.session_utils import CodenameSessionManager
from community.models import SponsorAccess
from community.partner_access import owner_matches
from .models import AgreementVersion, PartnerApplication, PartnerAgreementAcceptance, PFCUser


def current_partner_agreement():
    version = getattr(settings, "PFC_PARTNER_TERMS_VERSION", "")
    if not version:
        return None
    return AgreementVersion.objects.get(kind="partner", version=version, language="el")


class AcceptanceForm(forms.Form):
    representative_name = forms.CharField(label="Ονοματεπώνυμο εκπροσώπου", max_length=150)
    contact_email = forms.EmailField(label="Email επικοινωνίας")
    agreement = forms.IntegerField(widget=forms.HiddenInput)
    authorized = forms.BooleanField(label="Δηλώνω ότι έχω εξουσιοδότηση να ενεργώ για την επιχείρηση.")
    accept = forms.BooleanField(label="Διάβασα και αποδέχομαι τους Όρους Συνεργασίας.")


class ApplicationForm(AcceptanceForm):
    business_name = forms.CharField(label="Επωνυμία επιχείρησης", max_length=200)
    field_order = ["business_name", "representative_name", "contact_email", "agreement", "authorized", "accept"]


def verified_user(request):
    pk = request.session.get("pauth_verified_user_id")
    code = CodenameSessionManager.get_logged_in_codename(request)
    if not pk or not code:
        return None
    return PFCUser.objects.filter(pk=pk, is_active=True, player__codename_profile__codename=code).first()


def valid_version(form, agreement):
    if not form.is_valid():
        return False
    if form.cleaned_data["agreement"] != agreement.pk:
        form.add_error(None, "Οι όροι άλλαξαν. Ελέγξτε τη νέα έκδοση και αποδεχθείτε την εκ νέου.")
        return False
    return True


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def apply(request):
    agreement = current_partner_agreement()
    if not agreement:
        raise Http404
    user = verified_user(request)
    if not user:
        return render(request, "player_auth/partner_application_login.html", status=403)
    records = PartnerApplication.objects.filter(applicant=user).select_related("agreement").order_by("-accepted_at")
    form = ApplicationForm(request.POST if request.method == "POST" else None,
        initial={"agreement": agreement.pk, "representative_name": user.display_name, "contact_email": user.email})
    if request.method == "POST" and valid_version(form, agreement):
        fields = form.cleaned_data
        PartnerApplication.objects.get_or_create(
            applicant=user, agreement=agreement, business_name=fields["business_name"],
            defaults={"representative_name": fields["representative_name"], "contact_email": fields["contact_email"]})
        return redirect("player_auth:partner_apply")
    return render(request, "player_auth/partner_agreement.html",
        {"agreement": agreement, "form": form, "applications": records, "is_application": True})


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def owner_terms(request, link_id):
    access = get_object_or_404(SponsorAccess.objects.select_related("sponsor"), link_id=link_id)
    if not owner_matches(request.session, access):
        return HttpResponseForbidden()
    agreement = current_partner_agreement()
    records = PartnerAgreementAcceptance.objects.filter(sponsor=access.sponsor).select_related("agreement").order_by("-accepted_at")
    already = bool(agreement and records.filter(agreement=agreement).exists())
    form = None
    if agreement and not already:
        form = AcceptanceForm(request.POST if request.method == "POST" else None,
                              initial={"agreement": agreement.pk})
        if request.method == "POST" and valid_version(form, agreement):
            fields = form.cleaned_data
            with transaction.atomic():
                locked = get_object_or_404(SponsorAccess.objects.select_for_update().select_related("sponsor"), pk=access.pk)
                if not owner_matches(request.session, locked):
                    return HttpResponseForbidden()
                PartnerAgreementAcceptance.objects.get_or_create(sponsor=locked.sponsor, agreement=agreement,
                    defaults={"representative_name": fields["representative_name"],
                              "contact_email": fields["contact_email"], "owner_version": locked.owner_version})
            return redirect("community:partner_terms", link_id=link_id)
    return render(request, "player_auth/partner_agreement.html",
        {"agreement": agreement, "form": form, "acceptances": records, "sponsor": access.sponsor,
         "already": already, "link_id": link_id})
