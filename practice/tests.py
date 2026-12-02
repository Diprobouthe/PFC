from pathlib import Path
from io import BytesIO
import json

from pypdf import PdfReader
from unittest.mock import patch

from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase, TestCase

from practice.models import PracticeSession, Shot
from practice.utils import calculate_session_summary

from practice.templatetags.practice_display import percentage_of


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class PointingFairSemanticsTests(TestCase):
    def test_fair_and_far_are_unsuccessful_across_recorded_history_and_streaks(self):
        session = PracticeSession.objects.create(player_codename='POINTING_FAIR_TEST', practice_type='pointing')
        for outcome in ('perfect', 'good', 'fair', 'far', 'good'):
            Shot.objects.create(session=session, outcome=outcome)
        session.refresh_from_db()
        self.assertEqual(session.total_shots, 5)
        self.assertEqual(session.successful_shots, 3)
        self.assertEqual(session.hit_percentage, 60.0)
        summary = calculate_session_summary(session)
        self.assertEqual(summary['hit_percentage'], 60.0)
        self.assertEqual(summary['longest_streak'], 2)  # Fair breaks the positive streak.
        self.assertEqual(summary['first_miss_position'], 3)

    def test_historical_petit_perfect_is_still_successful(self):
        session = PracticeSession.objects.create(player_codename='LEGACY_POINTING', practice_type='pointing')
        for outcome in ('petit_perfect', 'fair', 'far'):
            Shot.objects.create(session=session, outcome=outcome)
        session.refresh_from_db()
        self.assertAlmostEqual(session.hit_percentage, 100 / 3)
        self.assertEqual(calculate_session_summary(session)['hit_percentage'], 33.3)

    def test_pointing_undo_returns_all_category_counts_and_fair_as_failure(self):
        from practice.views import undo_last_shot
        session = PracticeSession.objects.create(player_codename='UNDO_POINTING', practice_type='pointing')
        for outcome in ('perfect', 'good', 'fair', 'far'):
            Shot.objects.create(session=session, outcome=outcome)
        request = RequestFactory().post('/practice/api/undo-shot/')
        with patch('practice.views.CodenameSessionManager.is_logged_in', return_value=True), \
             patch('practice.views.CodenameSessionManager.get_logged_in_codename', return_value='UNDO_POINTING'):
            response = undo_last_shot(request)
        self.assertEqual(response.status_code, 200)
        stats = json.loads(response.content)['session_stats']
        self.assertEqual(stats['total_shots'], 3)
        self.assertEqual(stats['perfects'], 1)
        self.assertEqual(stats['goods'], 1)
        self.assertEqual(stats['fairs'], 1)
        self.assertEqual(stats['fars'], 0)
        self.assertEqual(stats['success_percentage'], 66.7)
        self.assertEqual(stats['current_streak'], 0)

    def test_shooting_accuracy_unchanged(self):
        session = PracticeSession.objects.create(player_codename='SHOOTING_FAIR_TEST', practice_type='shooting')
        for outcome in ('hit', 'petit_carreau', 'carreau', 'miss'):
            Shot.objects.create(session=session, outcome=outcome)
        session.refresh_from_db()
        self.assertEqual(session.hit_percentage, 75.0)
        self.assertEqual(calculate_session_summary(session)['longest_streak'], 3)


class PracticePdfShareTests(TestCase):
    def setUp(self):
        from django.urls import reverse
        self.session = PracticeSession.objects.create(
            player_codename='SHAREPDF', practice_type='pointing',
            distance='7m', sequence_tracking=True, is_active=False,
        )
        for outcome in ('perfect', 'good', 'fair', 'far'):
            Shot.objects.create(session=self.session, outcome=outcome)
        self.url = reverse('practice:session_summary_pdf', args=[self.session.id])

    def get_as_owner(self):
        with patch('practice.views.CodenameSessionManager.is_logged_in', return_value=True), \
             patch('practice.views.CodenameSessionManager.get_logged_in_codename', return_value='SHAREPDF'):
            return self.client.get(self.url)

    def test_download_is_a_real_pdf_with_all_shots_in_recorded_order(self):
        response = self.get_as_owner()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('attachment;', response['Content-Disposition'])
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertTrue(response.content.startswith(b'%PDF'))
        extracted = ' '.join(
            ' '.join((page.extract_text() or '').split())
            for page in PdfReader(BytesIO(response.content)).pages
        )
        self.assertIn('PFC - Practice Summary', extracted)
        self.assertIn('50.0%', extracted)  # Fair and Far are unsuccessful.
        self.assertIn('Recorded shot sequence', extracted)
        for label in ('#1 Perfect', '#2 Good', '#3 Fair', '#4 Far'):
            self.assertIn(label, extracted)
        self.assertLess(extracted.index('#1 Perfect'), extracted.index('#2 Good'))
        self.assertLess(extracted.index('#2 Good'), extracted.index('#3 Fair'))
        self.assertLess(extracted.index('#3 Fair'), extracted.index('#4 Far'))
        self.assertNotIn('SHAREPDF', extracted)  # Never disclose the login codename in a shared PDF.

    def test_cannot_export_someone_elses_training(self):
        with patch('practice.views.CodenameSessionManager.is_logged_in', return_value=True), \
             patch('practice.views.CodenameSessionManager.get_logged_in_codename', return_value='SOMEONE'):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_export_is_rejected(self):
        with patch('practice.views.CodenameSessionManager.is_logged_in', return_value=False):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_print_and_mobile_pdf_sharing_controls_exist(self):
        from django.template.loader import get_template
        get_template('practice/session_summary.html')
        source = (PROJECT_ROOT / 'practice/templates/practice/session_summary.html').read_text()
        self.assertIn('practice:session_summary_pdf', source)
        self.assertIn('id="sharePracticePdf"', source)
        self.assertIn('id="downloadPracticePdf"', source)
        self.assertIn('navigator.share({ files: [pdfFile]', source)
        self.assertIn('navigator.canShare({ files: [pdfFile] })', source)
        self.assertIn('downloadLink.click()', source)
        self.assertIn('window.print()', source)  # Existing print action is untouched.

    def test_sequence_off_is_disclosed_in_pdf(self):
        self.session.sequence_tracking = False
        self.session.save(update_fields=['sequence_tracking'])
        extracted = ' '.join(
            ' '.join((page.extract_text() or '').split())
            for page in PdfReader(BytesIO(self.get_as_owner().content)).pages
        )
        self.assertIn('Sequence tracking was OFF', extracted)


class PracticeTemplatePresentationTests(SimpleTestCase):
    def test_practice_home_compiles_and_keeps_existing_mode_routes(self):
        get_template("practice/practice_home.html")
        source = (PROJECT_ROOT / "practice" / "templates" / "practice" / "practice_home.html").read_text()
        self.assertIn("{% url 'practice:shooting_practice' %}", source)
        self.assertIn("{% url 'practice:pointing_practice' %}", source)
        self.assertIn("Start Shooting", source)
        self.assertIn("Start Pointing", source)

    def test_pointing_template_compiles_and_preserves_existing_control_contract(self):
        get_template("practice/pointing_practice.html")
        source = (PROJECT_ROOT / "practice" / "templates" / "practice" / "pointing_practice.html").read_text()
        for control_id in (
            "startSessionBtn",
            "perfectBtn",
            "goodBtn",
            "fairBtn",
            "farBtn",
            "undoBtn",
            "endSessionBtn",
            "totalShots",
            "successPercentage",
            "perfectCount",
            "goodCount",
            "fairCount",
            "farCount",
            "currentStreak",
            "shotHistory",
        ):
            self.assertIn(f'id="{control_id}"', source)
        for endpoint in ("practice:start_session", "practice:record_shot", "practice:undo_shot", "practice:end_session"):
            self.assertIn(endpoint, source)
        self.assertIn("pointing-outcome-grid", source)
        self.assertIn("Success Rate", source)
        self.assertIn("stats.success_percentage ?? stats.hit_percentage ?? 0", source)
        self.assertIn("button.classList.add('is-recording')", source)
        self.assertIn("btn.classList.toggle('is-pending'", source)
        self.assertIn(".shot-btn.is-recording", source)

    def test_session_summary_compiles_and_keeps_shooting_and_pointing_data_contract(self):
        get_template("practice/session_summary.html")
        source = (PROJECT_ROOT / "practice" / "templates" / "practice" / "session_summary.html").read_text()
        for value in (
            "summary.total_shots",
            "summary.hit_percentage",
            "summary.carreau_percentage",
            "summary.longest_streak",
            "summary.performance_note",
            "session.carreaux",
            "session.petit_carreaux",
            "session.hits",
            "session.misses",
            "session.perfects",
            "session.goods",
            "session.fairs",
            "session.fars",
            "shot.sequence_number",
        ):
            self.assertIn(value, source)
        for section in ("Performance Insights", "Shot Sequence", "summary-breakdown-grid", "summary-key-metrics", "summary-page"):
            self.assertIn(section, source)
        self.assertIn("{% url 'practice:shooting_practice' %}", source)
        self.assertIn("{% url 'practice:practice_home' %}", source)
        for percentage in (
            "session.perfects|percentage_of:summary.total_shots",
            "session.goods|percentage_of:summary.total_shots",
            "session.fairs|percentage_of:summary.total_shots",
            "session.fars|percentage_of:summary.total_shots",
        ):
            self.assertIn(percentage, source)
        self.assertIn("pointing-sequence-badge", source)
        self.assertIn("pointing-sequence-perfect", source)
        self.assertIn("pointing-sequence-good", source)
        self.assertIn("pointing-sequence-fair", source)
        self.assertIn("pointing-sequence-far", source)
        self.assertIn('Fair (unsuccessful)', source)

    def test_read_only_percentage_formatter_returns_real_category_percentages(self):
        self.assertEqual(percentage_of(1, 13), "7.7")
        self.assertEqual(percentage_of(7, 13), "53.8")
        self.assertEqual(percentage_of(3, 13), "23.1")
        self.assertEqual(percentage_of(2, 13), "15.4")
        self.assertEqual(percentage_of(0, 0), "0.0")


class PracticeLanguagePresentationTests(SimpleTestCase):
    def test_practice_labels_follow_active_django_language(self):
        from django.template import Context, Template
        from django.utils.translation import override
        source = (PROJECT_ROOT / "practice" / "templates" / "practice" / "practice_home.html").read_text()
        for en, el in (("Pointing Practice", "Προπόνηση πλασέ"), ("Shooting Practice", "Προπόνηση σουτ")):
            fragment = "{% if UI_LANGUAGE == 'el' %}" + el + "{% else %}" + en + "{% endif %}"
            self.assertIn(fragment, source)
            template = Template("{% load i18n %}{% get_current_language as UI_LANGUAGE %}" + fragment)
            for language, expected in (("el", el), ("en", en)):
                with override(language):
                    self.assertEqual(template.render(Context()), expected)

    def test_localized_practice_templates_compile(self):
        for name in ("practice_home", "pointing_practice", "shooting_practice", "session_summary", "session_history"):
            get_template(f"practice/{name}.html")


class PointingTacticalPackTests(TestCase):
    def post(self, view, payload, codename='TACTICAL_TEST'):
        request = RequestFactory().post('/practice/api/test/', data=json.dumps(payload),
                                        content_type='application/json')
        request.session = {}
        with patch('practice.views.CodenameSessionManager.is_logged_in', return_value=True), \
             patch('practice.views.CodenameSessionManager.get_logged_in_codename', return_value=codename):
            return view(request)

    def start_pack(self):
        from practice.views import start_session
        response = self.post(start_session, {'practice_type': 'pointing', 'distance': '8m',
                                            'drill_type': 'pointing_tactical', 'sequence_tracking': False})
        self.assertEqual(response.status_code, 200, response.content)
        session = PracticeSession.objects.get(pk=json.loads(response.content)['session_id'])
        self.assertEqual(session.drill_type, 'pointing_tactical')
        self.assertTrue(session.sequence_tracking)
        return session

    def test_pack_configuration(self):
        from practice.pointing_scenarios import (SCENARIOS, TOTAL_ATTEMPTS, MAX_SCORE,
                                               POINTS, scenario_for_attempt)
        self.assertEqual(len(SCENARIOS), 5)
        self.assertEqual(TOTAL_ATTEMPTS, 15)
        self.assertEqual(MAX_SCORE, 75)
        self.assertEqual(POINTS, {'perfect': 5, 'good': 3, 'fair': 1, 'far': 0})
        self.assertEqual([scenario_for_attempt(n) for n in range(15)], [n for n in range(1, 6) for _ in range(3)])
        self.assertIsNone(scenario_for_attempt(15))

    def test_pack_records_full_order_and_rejects_sixteenth_attempt(self):
        from practice.views import record_shot
        from practice.pointing_scenarios import pack_breakdown
        session = self.start_pack()
        for i in range(15):
            response = self.post(record_shot, {'session_id': str(session.pk),
                                             'expected_shots': i, 'outcome': 'perfect'})
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(json.loads(response.content)['session_stats']['scenario_score'], (i+1)*5)
        shots = list(session.shots.order_by('sequence_number'))
        self.assertEqual([s.atelier for s in shots], [n for n in range(1, 6) for _ in range(3)])
        self.assertTrue(all(s.shot_distance == '8m' for s in shots))
        self.assertEqual([row['score'] for row in pack_breakdown(shots)], [15]*5)
        self.assertEqual(self.post(record_shot, {'session_id': str(session.pk),
                         'expected_shots': 15, 'outcome': 'perfect'}).status_code, 409)
        session.refresh_from_db()
        self.assertEqual(session.total_shots, 15)
        self.assertEqual(session.hit_percentage, 100.0)

    def test_undo_reopens_previous_scenario_and_score(self):
        from practice.views import record_shot, undo_last_shot
        session = self.start_pack()
        for i, outcome in enumerate(('perfect', 'good', 'fair', 'far', 'perfect')):
            response = self.post(record_shot, {'session_id': str(session.pk),
                                'expected_shots': i, 'outcome': outcome})
            self.assertEqual(response.status_code, 200, response.content)
        # Undo three times, crossing the boundary back into scenario 1.
        for expected, score in ((4, 9), (3, 9), (2, 8)):
            response = self.post(undo_last_shot, {'session_id': str(session.pk)})
            self.assertEqual(response.status_code, 200, response.content)
            stats = json.loads(response.content)['session_stats']
            self.assertEqual(stats['total_shots'], expected)
            self.assertEqual(stats['scenario_score'], score)
        response = self.post(record_shot, {'session_id': str(session.pk),
                              'expected_shots': 2, 'outcome': 'good'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(session.shots.last().atelier, 1)
        self.assertEqual(json.loads(response.content)['session_stats']['scenario_score'], 11)

    def test_reject_stale_wrong_type_and_other_player_attempts(self):
        from practice.views import record_shot
        session = self.start_pack()
        payload = {'session_id': str(session.pk), 'expected_shots': 0, 'outcome': 'hit'}
        self.assertEqual(self.post(record_shot, payload).status_code, 400)
        payload['outcome'] = 'perfect'
        self.assertEqual(self.post(record_shot, payload, codename='OTHER').status_code, 409)
        self.assertEqual(self.post(record_shot, payload).status_code, 200)
        self.assertEqual(self.post(record_shot, payload).status_code, 409)
        self.assertEqual(session.shots.count(), 1)

    def test_open_pointing_unchanged_and_pack_requires_measured_distance(self):
        from practice.views import start_session, record_shot
        payload = {'practice_type': 'pointing', 'distance': 'ing', 'drill_type': 'pointing_tactical'}
        self.assertEqual(self.post(start_session, payload).status_code, 400)
        payload['drill_type'] = ''
        response = self.post(start_session, payload)
        self.assertEqual(response.status_code, 200, response.content)
        session = PracticeSession.objects.get(pk=json.loads(response.content)['session_id'])
        self.assertEqual(session.drill_type, '')
        response = self.post(record_shot, {'session_id': str(session.pk), 'outcome': 'good'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(session.shots.last().atelier)
        self.assertNotIn('scenario_score', json.loads(response.content)['session_stats'])

    def test_shooting_cannot_activate_pointing_pack(self):
        from practice.views import start_session
        response = self.post(start_session, {'practice_type': 'shooting', 'distance': '7m',
                                            'drill_type': 'pointing_tactical'})
        self.assertEqual(response.status_code, 200, response.content)
        session = PracticeSession.objects.get(pk=json.loads(response.content)['session_id'])
        self.assertEqual(session.drill_type, '')


class GuidedShootingBudgetTests(TestCase):
    def post(self, view, payload, codename):
        request = RequestFactory().post('/practice/api/test/', data=json.dumps(payload),
                                        content_type='application/json')
        request.session = {}
        with patch('practice.views.CodenameSessionManager.is_logged_in', return_value=True), \
             patch('practice.views.CodenameSessionManager.get_logged_in_codename', return_value=codename):
            return view(request)

    def test_three_boule_modes_record_fifteen_and_reject_sixteenth(self):
        from practice.views import record_shot, undo_last_shot
        from practice.guided_limits import THREE_BOULE_DRILLS, total_attempts, max_score
        for drill in sorted(THREE_BOULE_DRILLS):
            with self.subTest(drill=drill):
                codename = 'BUDGET_' + drill
                session = PracticeSession.objects.create(player_codename=codename,
                    practice_type='shooting', drill_type=drill)
                self.assertEqual(total_attempts(drill), 15)
                self.assertEqual(max_score(drill), 75)
                payload = {'session_id': str(session.pk), 'shot_distance': '7m',
                           'outcome': 'tdp_carreau'}
                wrong = {**payload, 'atelier': 2, 'expected_shots': 0}
                self.assertEqual(self.post(record_shot, wrong, codename).status_code, 409)
                for i in range(15):
                    outcome = 'tdp_jack_reussi' if drill == 'tactical' and i >= 12 else 'tdp_carreau'
                    data = {**payload, 'atelier': i // 3 + 1, 'expected_shots': i, 'outcome': outcome}
                    response = self.post(record_shot, data, codename)
                    self.assertEqual(response.status_code, 200, response.content)
                    self.assertEqual(json.loads(response.content)['session_stats']['tdp_score'], (i+1)*5)
                session.refresh_from_db()
                self.assertEqual(session.total_shots, 15)
                self.assertEqual(session.tdp_score, 75)
                self.assertEqual(list(session.shots.values_list('atelier', flat=True)), [n for n in range(1,6) for _ in range(3)])
                self.assertEqual(self.post(record_shot, {**payload, 'atelier': 5, 'expected_shots': 15}, codename).status_code, 409)
                self.assertEqual(self.post(undo_last_shot, {'session_id': str(session.pk)}, codename).status_code, 200)
                response = self.post(record_shot, {**payload, 'atelier': 5, 'expected_shots': 14, 'outcome': outcome}, codename)
                self.assertEqual(response.status_code, 200, response.content)

    def test_official_tdp_remains_twenty_shots(self):
        from practice.views import record_shot
        from practice.guided_limits import total_attempts, max_score
        session = PracticeSession.objects.create(player_codename='BUDGET_TDP',
            practice_type='shooting', drill_type='tir_de_precision')
        self.assertEqual(total_attempts(session.drill_type), 20)
        self.assertEqual(max_score(session.drill_type), 100)
        for i in range(20):
            outcome = 'tdp_jack_reussi' if i >= 16 else 'tdp_carreau'
            response = self.post(record_shot, {'session_id': str(session.pk),
                'atelier': i // 4 + 1, 'shot_distance': '7m', 'outcome': outcome}, 'BUDGET_TDP')
            self.assertEqual(response.status_code, 200, response.content)
        session.refresh_from_db()
        self.assertEqual(session.total_shots, 20)
        self.assertEqual(session.tdp_score, 100)

    def test_guided_templates_compile(self):
        get_template('practice/shooting_practice.html')
        get_template('practice/session_summary.html')
