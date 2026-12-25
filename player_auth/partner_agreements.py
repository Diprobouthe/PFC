from django import forms
from django.db import transaction
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from pfc_core.session_utils import CodenameSessionManager
from community.models import SponsorAccess
from community.partner_access import owner_matches
from .models import PartnerApplication, PartnerAgreementAcceptance, PFCUser
from .agreement_languages import active_agreement, same_version, agreement_context


def current_partner_agreement(request=None):
    return active_agreement("partner", request)


class AcceptanceForm(forms.Form):
    representative_name = forms.CharField(max_length=150)
    contact_email = forms.EmailField()
    agreement = forms.IntegerField(widget=forms.HiddenInput)
    authorized = forms.BooleanField()
    accept = forms.BooleanField()

    def __init__(self, *args, ui, **kwargs):
        self.ui = ui
        super().__init__(*args, **kwargs)
        for field, key in (("representative_name", "representative"), ("contact_email", "email"),
                           ("authorized", "authorized"), ("accept", "accept_partner"),
                           ("business_name", "business")):
            if field in self.fields:
                self.fields[field].label = ui[key]


class ApplicationForm(AcceptanceForm):
    business_name = forms.CharField(max_length=200)
    field_order = ["business_name", "representative_name", "contact_email", "agreement", "authorized", "accept"]


def verified_user(request):
    pk = request.session.get("pauth_verified_user_id")
    code = CodenameSessionManager.get_logged_in_codename(request)
    if not pk or not code:
        return None
    return PFCUser.objects.filter(pk=pk, is_active=True, player__codename_profile__codename=code).first()


def valid_version(form, agreement):
    valid = form.is_valid()
    if form.cleaned_data.get("agreement") != agreement.pk:
        form.add_error(None, form.ui["changed"])
        # Show the current ID and require a fresh explicit checkbox on retry.
        form.data = form.data.copy()
        form.data["agreement"] = agreement.pk
        form.data["accept"] = ""
        return False
    return valid


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def apply(request):
    agreement = current_partner_agreement(request)
    if not agreement:
        raise Http404
    context = agreement_context(agreement)
    user = verified_user(request)
    if not user:
        return render(request, "player_auth/partner_application_login.html", context, status=403)
    records = PartnerApplication.objects.filter(applicant=user).select_related("agreement").order_by("-accepted_at")
    form = ApplicationForm(request.POST if request.method == "POST" else None,
        ui=context["agreement_ui"], initial={"agreement": agreement.pk, "representative_name": user.display_name, "contact_email": user.email})
    if request.method == "POST" and valid_version(form, agreement):
        fields = form.cleaned_data
        with transaction.atomic():
            PFCUser.objects.select_for_update().get(pk=user.pk)
            if not PartnerApplication.objects.filter(applicant=user, business_name=fields["business_name"],
                                                     **same_version(agreement)).exists():
                PartnerApplication.objects.create(
                    applicant=user, agreement=agreement, business_name=fields["business_name"],
                    representative_name=fields["representative_name"], contact_email=fields["contact_email"])
        return redirect(f"{request.path}?lang={agreement.language}")
    return render(request, "player_auth/partner_agreement.html",
        {**context, "form": form, "applications": records, "is_application": True})


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def owner_terms(request, link_id):
    access = get_object_or_404(SponsorAccess.objects.select_related("sponsor"), link_id=link_id)
    if not owner_matches(request.session, access):
        return HttpResponseForbidden()
    agreement = current_partner_agreement(request)
    context = agreement_context(agreement)
    records = PartnerAgreementAcceptance.objects.filter(sponsor=access.sponsor).select_related("agreement").order_by("-accepted_at")
    already = bool(agreement and records.filter(**same_version(agreement)).exists())
    form = None
    if agreement and not already:
        form = AcceptanceForm(request.POST if request.method == "POST" else None,
                              ui=context["agreement_ui"], initial={"agreement": agreement.pk})
        if request.method == "POST" and valid_version(form, agreement):
            fields = form.cleaned_data
            with transaction.atomic():
                locked = get_object_or_404(SponsorAccess.objects.select_for_update().select_related("sponsor"), pk=access.pk)
                if not owner_matches(request.session, locked):
                    return HttpResponseForbidden()
                if not PartnerAgreementAcceptance.objects.filter(sponsor=locked.sponsor, **same_version(agreement)).exists():
                    PartnerAgreementAcceptance.objects.create(sponsor=locked.sponsor, agreement=agreement,
                        representative_name=fields["representative_name"], contact_email=fields["contact_email"],
                        owner_version=locked.owner_version)
            return redirect(f"{request.path}?lang={agreement.language}")
    return render(request, "player_auth/partner_agreement.html",
        {**context, "form": form, "acceptances": records, "sponsor": access.sponsor,
         "already": already, "link_id": link_id})
