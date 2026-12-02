from datetime import timedelta
import json
from unittest.mock import patch

from django.contrib.sessions.backends.db import SessionStore
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from django.template.loader import get_template

from billboard.models import BillboardEntry
from billboard.presence_query import current_player_court_presence
from billboard.presence_prefs import UserPresencePrefs
from courts.models import CourtComplex
from practice.models import PracticeSession
from practice.views import start_session, PRACTICE_GRANTS_KEY, PRACTICE_SELECTED_KEY


@override_settings(PFC_FRIENDLY_COURT_PROXIMITY_METERS=200)
class PracticeVenueTests(TestCase):
    def setUp(self):
        self.court = CourtComplex.objects.create(name='Physical venue', latitude=38, longitude=23)
        self.virtual = CourtComplex.objects.create(name='Virtual Courts')
        self.gps = {'latitude': 38, 'longitude': 23, 'accuracy': 5}

    def start(self, mode='pointing', operator='OWNER1', owner=None, **extra):
        request = RequestFactory().post('/practice/api/start-session/', data=json.dumps({
            'practice_type': mode, 'distance': '7m', 'resolve_location': True, **extra
        }), content_type='application/json')
        request.session = SessionStore()
        if owner:
            key = f'{owner}:{mode}'
            request.session[PRACTICE_GRANTS_KEY] = {key: {'codename': owner, 'practice_type': mode, 'session_id': None}}
            request.session[PRACTICE_SELECTED_KEY] = key
        with patch('practice.views.CodenameSessionManager.is_logged_in', return_value=True), patch(
            'practice.views.CodenameSessionManager.get_logged_in_codename', return_value=operator
        ):
            response = start_session(request)
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)

    def test_existing_presence_avoids_gps_and_reuses_row(self):
        entry = BillboardEntry.objects.create(codename='OWNER1', court_complex=self.court, action_type='AT_COURTS')
        with patch('practice.venue.resolve_presence_venue') as gps:
            result = self.start()
            gps.assert_not_called()
        self.assertTrue(result['success'])
        self.assertEqual(PracticeSession.objects.get(pk=result['session_id']).court_complex, self.court)
        self.assertEqual(BillboardEntry.objects.count(), 1)
        self.assertEqual(BillboardEntry.objects.first().pk, entry.pk)

    def test_gps_is_requested_then_qr_registers_both_people(self):
        self.assertEqual(self.start(owner='PLAYER')['location_status'], 'location_required')
        self.assertFalse(PracticeSession.objects.exists())
        UserPresencePrefs.objects.create(codename='PLAYER', last_anonymous_choice=True)
        result = self.start(owner='PLAYER', location=self.gps)
        self.assertTrue(result['success'])
        session = PracticeSession.objects.get(pk=result['session_id'])
        self.assertEqual(session.player_codename, 'PLAYER')
        self.assertEqual(session.court_complex, self.court)
        for code in ('OWNER1', 'PLAYER'):
            entry = current_player_court_presence(code).get()
            self.assertEqual(entry.court_complex, self.court)
            self.assertAlmostEqual((entry.expires_at-timezone.now()).total_seconds(), 7200, delta=5)
        self.assertTrue(BillboardEntry.objects.get(codename='PLAYER').is_anonymous)

    def test_inherited_location_registers_missing_qr_participant(self):
        BillboardEntry.objects.create(codename='OWNER1', court_complex=self.court, action_type='AT_COURTS')
        result = self.start(owner='PLAYER')
        self.assertTrue(result['success'])
        self.assertEqual(current_player_court_presence('PLAYER').get().court_complex, self.court)
        self.assertEqual(BillboardEntry.objects.count(), 2)

    def test_valid_outside_location_is_virtual_without_presence(self):
        result = self.start(mode='shooting', location={'latitude': 40, 'longitude': 25, 'accuracy': 5},
                            court_complex_id=self.court.pk)
        self.assertEqual(result['location_status'], 'virtual')
        self.assertEqual(PracticeSession.objects.get(pk=result['session_id']).court_complex, self.virtual)
        self.assertFalse(BillboardEntry.objects.exists())

    def test_denied_location_and_arbitrary_court_id_never_prevent_practice(self):
        result = self.start(location=None, court_complex_id=self.court.pk)
        self.assertTrue(result['success'])
        self.assertEqual(result['location_status'], 'unknown')
        self.assertIsNone(PracticeSession.objects.get(pk=result['session_id']).court_complex)
        self.assertFalse(BillboardEntry.objects.exists())

    def test_expired_presence_requests_gps(self):
        entry = BillboardEntry.objects.create(codename='OWNER1', court_complex=self.court, action_type='AT_COURTS')
        BillboardEntry.objects.filter(pk=entry.pk).update(created_at=timezone.now()-timedelta(hours=3))
        self.assertEqual(self.start()['location_status'], 'location_required')

    def test_presence_refreshes_only_below_one_hour(self):
        entry = BillboardEntry.objects.create(codename='OWNER1', court_complex=self.court, action_type='AT_COURTS')
        BillboardEntry.objects.filter(pk=entry.pk).update(created_at=timezone.now()-timedelta(minutes=75))
        result = self.start()
        self.assertTrue(result['success'])
        entry.refresh_from_db()
        self.assertAlmostEqual((entry.expires_at-timezone.now()).total_seconds(), 7200, delta=5)
        self.assertEqual(BillboardEntry.objects.count(), 1)

    def test_location_resolver_failure_is_nonfatal(self):
        with patch('practice.views.resolve_practice_venue', side_effect=RuntimeError('test')):
            result = self.start()
        self.assertTrue(result['success'])
        self.assertEqual(result['location_status'], 'unknown')

    def test_shared_templates_compile(self):
        for name in ('_venue_start', 'pointing_practice', 'shooting_practice'):
            get_template(f'practice/{name}.html')
