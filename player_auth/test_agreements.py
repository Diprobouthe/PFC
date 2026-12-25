from django.test import TestCase, Client, override_settings
from django.urls import reverse
from .models import AgreementVersion, EmailOTP, PFCUser, UserAgreementAcceptance

@override_settings(PFC_USER_TERMS_VERSION="1.0")
class AgreementTests(TestCase):
    def setUp(self):
        self.client.cookies["django_language"] = "el"
        self.agreement = AgreementVersion.objects.get(kind="user", version="1.0", language="el")
        self.url = reverse("player_auth:terms")

    def login(self, email="terms@example.com"):
        otp = EmailOTP.create_for_email(email)
        session = self.client.session
        session["pauth_pending_email"] = email
        session.save()
        return self.client.post(reverse("player_auth:email_verify"), {"code": otp.code})

    def accept(self, **kwargs):
        return self.client.post(self.url, {"agreement": self.agreement.pk, "accept": "yes", **kwargs})

    def test_seed_and_first_login_requires_explicit_acceptance(self):
        self.assertIn("Δεν χρειάζεται να είσαι αθλητής", self.agreement.body)
        self.assertIn("Άρθρο 15", self.agreement.body)
        self.assertRedirects(self.login(), self.url, fetch_redirect_response=False)
        user = PFCUser.objects.get(email="terms@example.com")
        self.assertIsNone(user.player_id)
        self.assertFalse(self.client.session.get("session_active"))
        self.assertContains(self.client.get(self.url), "TL;DR")
        self.assertEqual(self.accept(accept="").status_code, 200)
        self.assertEqual(self.accept(agreement="invalid").status_code, 200)
        self.assertFalse(UserAgreementAcceptance.objects.exists())
        self.assertRedirects(self.accept(), "/", fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertIsNotNone(user.player_id)
        self.assertTrue(self.client.session["session_active"])
        self.assertEqual(UserAgreementAcceptance.objects.filter(user=user, agreement=self.agreement).count(), 1)
        self.assertRedirects(self.login(), "/", fetch_redirect_response=False)
        self.assertEqual(UserAgreementAcceptance.objects.count(), 1)

    def test_new_version_only_on_next_authentication(self):
        self.login()
        self.accept()
        newer = AgreementVersion.objects.create(kind="user", version="2.0", language="el", body="New terms")
        with override_settings(PFC_USER_TERMS_VERSION="2.0"):
            self.assertTrue(self.client.session["session_active"])
            self.assertRedirects(self.login(), self.url, fetch_redirect_response=False)
            self.assertEqual(self.accept().status_code, 200)
            self.assertRedirects(self.accept(agreement=newer.pk), "/", fetch_redirect_response=False)
        self.assertEqual(UserAgreementAcceptance.objects.count(), 2)

    def test_existing_unaccepted_account_not_backdated(self):
        user = PFCUser.objects.create(email="existing@example.com", provider="email")
        user.create_and_link_player()
        self.assertRedirects(self.login(user.email), self.url, fetch_redirect_response=False)
        self.assertFalse(UserAgreementAcceptance.objects.filter(user=user).exists())

    def test_no_pending_identity_or_expired_session(self):
        self.assertRedirects(self.accept(), reverse("player_auth:login"), fetch_redirect_response=False)
        self.login()
        session = self.client.session
        session["pauth_terms_started"] = 0
        session.save()
        self.assertRedirects(self.accept(), reverse("player_auth:login"), fetch_redirect_response=False)
        self.assertFalse(UserAgreementAcceptance.objects.exists())

    def test_csrf_required(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(self.url, {"accept": "yes", "agreement": self.agreement.pk}).status_code, 403)

    def test_cancel_does_not_accept(self):
        self.login()
        self.client.get(reverse("player_auth:logout"))
        self.assertFalse(UserAgreementAcceptance.objects.exists())
        self.assertFalse(self.client.session.get("session_active"))

    def test_all_languages_available_and_acceptance_is_cross_language(self):
        self.login()
        for code in ("el", "en", "fr", "th"):
            response = self.client.get(self.url, {"lang": code})
            selected = AgreementVersion.objects.get(kind="user", version="1.0", language=code)
            self.assertEqual(response.context["agreement"], selected)
            self.assertContains(response, f'lang="{code}"')
            self.assertEqual(len(selected.body.splitlines()), len(self.agreement.body.splitlines()))
        english = AgreementVersion.objects.get(kind="user", version="1.0", language="en")
        self.assertEqual(self.client.post(self.url + "?lang=fr", {"agreement": english.pk, "accept": "yes"}).status_code, 200)
        self.assertFalse(UserAgreementAcceptance.objects.exists())
        self.assertRedirects(self.client.post(self.url + "?lang=en", {"agreement": english.pk, "accept": "yes"}), "/", fetch_redirect_response=False)
        self.assertEqual(UserAgreementAcceptance.objects.get().agreement, english)
        self.client.cookies["django_language"] = "el"
        self.assertRedirects(self.login(), "/", fetch_redirect_response=False)
        self.assertEqual(UserAgreementAcceptance.objects.count(), 1)

    def test_legacy_acceptance_survives_language_change_and_default_is_app_locale(self):
        self.login()
        self.accept()
        self.client.cookies["django_language"] = "en"
        self.assertRedirects(self.login(), "/", fetch_redirect_response=False)
        self.assertEqual(UserAgreementAcceptance.objects.get().agreement, self.agreement)
        self.login("other@example.test")
        self.assertEqual(self.client.get(self.url).context["agreement"].language, "en")
        self.assertEqual(self.client.get(self.url, {"lang": "invalid"}).context["agreement"].language, "el")
