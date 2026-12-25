from django.test import TestCase, Client, override_settings
from django.urls import reverse
from community.models import Sponsor
from community.partner_access import configure_access
from .models import AgreementVersion, EmailOTP, PFCUser, PartnerApplication, PartnerAgreementAcceptance


@override_settings(PFC_PARTNER_TERMS_VERSION="1.5", PFC_USER_TERMS_VERSION="", COMMUNITY_ECONOMY_ENABLED=True)
class PartnerAgreementTests(TestCase):
    def setUp(self):
        self.client.cookies["django_language"] = "el"
        self.agreement = AgreementVersion.objects.get(kind="partner", version="1.5", language="el")
        self.sponsor = Sponsor.objects.create(name="Existing partner")
        configure_access(self.sponsor, pin="82197463", owner_pin="93728146")
        self.access = self.sponsor.partner_access
        self.desk = reverse("community:partner", args=[self.access.link_id])
        self.terms = reverse("community:partner_terms", args=[self.access.link_id])
        self.apply = reverse("player_auth:partner_apply")
        self.data = {"representative_name": "Test Owner", "contact_email": "owner@example.test",
                     "agreement": self.agreement.pk, "authorized": "on", "accept": "on"}

    def login_owner(self):
        self.client.post(self.desk, {"action": "login", "pin": "82197463"})
        self.client.post(self.desk, {"action": "owner_login", "pin": "93728146"})

    def test_staff_cannot_accept_or_see_owner_agreement(self):
        self.assertEqual(self.client.get(self.terms).status_code, 403)
        self.client.post(self.desk, {"action": "login", "pin": "82197463"})
        self.assertEqual(self.client.post(self.terms, self.data).status_code, 403)
        self.assertFalse(PartnerAgreementAcceptance.objects.exists())

    def test_owner_explicitly_accepts_new_version_and_preserves_history(self):
        self.login_owner()
        self.assertContains(self.client.get(self.terms), "Άρθρο 12")
        self.assertContains(self.client.get(self.desk), "Νέοι όροι συνεργασίας")
        self.assertEqual(self.client.post(self.terms, {**self.data, "accept": ""}).status_code, 200)
        self.assertFalse(PartnerAgreementAcceptance.objects.exists())
        self.assertEqual(self.client.post(self.terms, self.data).status_code, 302)
        self.assertEqual(PartnerAgreementAcceptance.objects.count(), 1)
        self.client.post(self.terms, self.data)
        self.assertEqual(PartnerAgreementAcceptance.objects.count(), 1)
        newer = AgreementVersion.objects.create(kind="partner", version="2.0", language="el", body="New terms")
        with override_settings(PFC_PARTNER_TERMS_VERSION="2.0"):
            self.assertContains(self.client.get(self.terms), "New terms")
            self.assertEqual(self.client.post(self.terms, self.data).status_code, 200)
            self.assertEqual(PartnerAgreementAcceptance.objects.count(), 1)
            self.assertEqual(self.client.get(self.desk).status_code, 200)
            self.assertEqual(self.client.post(self.terms, {**self.data, "agreement": newer.pk}).status_code, 302)
        self.assertEqual(PartnerAgreementAcceptance.objects.count(), 2)

    def test_revoked_owner_session_cannot_accept(self):
        self.login_owner()
        configure_access(self.sponsor, revoke_owner=True)
        self.assertEqual(self.client.post(self.terms, self.data).status_code, 403)
        self.assertFalse(PartnerAgreementAcceptance.objects.exists())

    def test_application_requires_verified_identity_and_never_activates(self):
        data = {**self.data, "business_name": "New business"}
        self.assertEqual(self.client.post(self.apply, data).status_code, 403)
        otp = EmailOTP.create_for_email("applicant@example.test")
        session = self.client.session
        session["pauth_pending_email"] = otp.email
        session.save()
        self.client.post(reverse("player_auth:email_verify"), {"code": otp.code})
        user = PFCUser.objects.get(email=otp.email)
        self.assertEqual(self.client.post(self.apply, {**data, "authorized": ""}).status_code, 200)
        self.assertFalse(PartnerApplication.objects.exists())
        self.assertEqual(self.client.post(self.apply, data).status_code, 302)
        self.assertEqual(self.client.post(self.apply, data).status_code, 302)
        application = PartnerApplication.objects.get(applicant=user)
        self.assertEqual(application.status, "pending")
        self.assertIsNone(application.sponsor)
        self.assertFalse(Sponsor.objects.filter(name="New business").exists())
        self.assertContains(self.client.get(self.apply), "New business")

    def test_csrf_required(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.terms, self.data).status_code, 403)

    def test_owner_switches_language_without_reaccepting(self):
        self.login_owner()
        for code in ("el", "en", "fr", "th"):
            response = self.client.get(self.terms, {"lang": code})
            selected = AgreementVersion.objects.get(kind="partner", version="1.5", language=code)
            self.assertEqual(response.context["agreement"], selected)
            self.assertEqual(len(selected.body.splitlines()), len(self.agreement.body.splitlines()))
        french = AgreementVersion.objects.get(kind="partner", version="1.5", language="fr")
        self.assertEqual(self.client.post(self.terms + "?lang=th", {**self.data, "agreement": french.pk}).status_code, 200)
        self.assertFalse(PartnerAgreementAcceptance.objects.exists())
        self.assertEqual(self.client.post(self.terms + "?lang=fr", {**self.data, "agreement": french.pk}).status_code, 302)
        response = self.client.get(self.terms, {"lang": "en"})
        self.assertTrue(response.context["already"])
        self.assertIsNone(response.context["form"])
        self.assertEqual(PartnerAgreementAcceptance.objects.get().agreement, french)
        self.assertNotContains(self.client.get(self.desk), "Νέοι όροι συνεργασίας")
        self.client.post(self.terms, self.data)
        self.assertEqual(PartnerAgreementAcceptance.objects.count(), 1)

    def test_application_language_switch_does_not_duplicate_application(self):
        otp = EmailOTP.create_for_email("multilingual@example.test")
        session = self.client.session
        session["pauth_pending_email"] = otp.email
        session.save()
        self.client.post(reverse("player_auth:email_verify"), {"code": otp.code})
        thai = AgreementVersion.objects.get(kind="partner", version="1.5", language="th")
        data = {**self.data, "business_name": "Multilingual business", "agreement": thai.pk}
        self.assertEqual(self.client.post(self.apply + "?lang=th", data).status_code, 302)
        self.assertEqual(self.client.post(self.apply + "?lang=el", {**data, "agreement": self.agreement.pk}).status_code, 302)
        self.assertEqual(PartnerApplication.objects.get().agreement, thai)
        self.assertEqual(PartnerApplication.objects.get().status, "pending")
        self.assertEqual(PartnerApplication.objects.count(), 1)
