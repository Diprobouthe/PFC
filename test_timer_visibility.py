"""Timer regression checks using repository-relative paths."""
from pathlib import Path
import os
from datetime import timedelta
from django.utils import timezone
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parent

class TimerVisibilityTests(SimpleTestCase):
    def test_timer_properties_and_templates(self):
        def test(name, condition, detail=""):
            with self.subTest(check=name):
                self.assertTrue(condition, detail or name)
        # ─── 1. Model timer properties ───
        print("\n=== 1. FriendlyGame timer properties ===")
        from friendly_games.models import FriendlyGame
        
        fg = FriendlyGame()
        fg.is_timed = True
        fg.time_limit_minutes = 45
        fg.status = 'ACTIVE'
        fg.timer_started_at = timezone.now() - timedelta(minutes=10)
        
        test("time_remaining_seconds > 0 for active timed game",
             fg.time_remaining_seconds is not None and fg.time_remaining_seconds > 0,
             f"got {fg.time_remaining_seconds}")
        
        test("timer_total_seconds = 2700 for 45min game",
             fg.timer_total_seconds == 2700,
             f"got {fg.timer_total_seconds}")
        
        test("is_time_expired = False when 35min remain",
             fg.is_time_expired == False,
             f"got {fg.is_time_expired}")
        
        # Expired game
        fg2 = FriendlyGame()
        fg2.is_timed = True
        fg2.time_limit_minutes = 10
        fg2.status = 'ACTIVE'
        fg2.timer_started_at = timezone.now() - timedelta(minutes=15)
        
        test("is_time_expired = True when timer exceeded",
             fg2.is_time_expired == True,
             f"got {fg2.is_time_expired}")
        
        test("time_remaining_seconds = 0 when expired",
             fg2.time_remaining_seconds == 0,
             f"got {fg2.time_remaining_seconds}")
        
        # Untimed game
        fg3 = FriendlyGame()
        fg3.is_timed = False
        fg3.status = 'ACTIVE'
        
        test("time_remaining_seconds = None for untimed game",
             fg3.time_remaining_seconds is None,
             f"got {fg3.time_remaining_seconds}")
        
        test("timer_total_seconds = None for untimed game",
             fg3.timer_total_seconds is None,
             f"got {fg3.timer_total_seconds}")
        
        # ─── 2. Match timer properties ───
        print("\n=== 2. Match timer_total_seconds property ===")
        from matches.models import Match
        
        m = Match()
        m.time_limit_minutes = 60
        
        test("Match.timer_total_seconds = 3600 for 60min match",
             m.timer_total_seconds == 3600,
             f"got {m.timer_total_seconds}")
        
        m2 = Match()
        m2.time_limit_minutes = None
        
        test("Match.timer_total_seconds = None when no limit",
             m2.timer_total_seconds is None,
             f"got {m2.timer_total_seconds}")
        
        # ─── 3. Template partial files exist ───
        print("\n=== 3. Timer partial templates exist ===")
        partials_dir = str(ROOT / 'templates/partials')
        
        for name in ['timer_card.html', 'timer_bar.html', 'timer_badge.html', 'timer_countdown_js.html']:
            path = os.path.join(partials_dir, name)
            test(f"{name} exists", os.path.isfile(path), f"not found at {path}")
        
        # ─── 4. Timer includes in templates ───
        print("\n=== 4. Timer includes in patched templates ===")
        
        templates_to_check = {
            'friendly game_detail': str(ROOT / 'friendly_games/templates/friendly_games/game_detail.html'),
            'friendly submit_score': str(ROOT / 'friendly_games/templates/friendly_games/submit_score.html'),
            'friendly validate_result': str(ROOT / 'friendly_games/templates/friendly_games/validate_result.html'),
            'tournament match_submit_result': str(ROOT / 'templates/matches/match_submit_result.html'),
            'tournament match_validate_result': str(ROOT / 'templates/matches/match_validate_result.html'),
            'match_status_table (spectator)': str(ROOT / 'templates/matches/partials/match_status_table.html'),
            'tournament_detail': str(ROOT / 'templates/tournaments/tournament_detail.html'),
            'tournament_overview': str(ROOT / 'tournaments/templates/tournaments/tournament_overview.html'),
        }
        
        for label, path in templates_to_check.items():
            with open(path, 'r') as f:
                content = f.read()
            has_timer = 'timer_' in content or 'timer-badge' in content or 'timer-text' in content
            if label == 'tournament match_submit_result':
                has_timer = all(marker in content for marker in ('match.time_remaining_display', 'srTimerDisplay', 'srTimerBar', "match.status == 'active'"))
            if label == 'tournament_overview':
                cards = (ROOT / 'tournaments/templates/tournaments/partials/tournament_overview_cards.html').read_text()
                has_timer = all(marker in cards for marker in ('card.timer_deadline_epoch', 'data-timer-deadline', 'data-timer-value', 'card.timer_display'))
            test(f"{label} has timer reference", has_timer, "no timer reference found")
        
        # ─── 5. Timer countdown JS in templates ───
        print("\n=== 5. Countdown JS in patched templates ===")
        
        countdown_templates = {
            'friendly game_detail': str(ROOT / 'friendly_games/templates/friendly_games/game_detail.html'),
            'friendly submit_score': str(ROOT / 'friendly_games/templates/friendly_games/submit_score.html'),
            'friendly validate_result': str(ROOT / 'friendly_games/templates/friendly_games/validate_result.html'),
            'tournament match_submit_result': str(ROOT / 'templates/matches/match_submit_result.html'),
            'tournament match_validate_result': str(ROOT / 'templates/matches/match_validate_result.html'),
            'match_status_table (spectator)': str(ROOT / 'templates/matches/partials/match_status_table.html'),
            'tournament_detail': str(ROOT / 'templates/tournaments/tournament_detail.html'),
            'tournament_overview': str(ROOT / 'tournaments/templates/tournaments/tournament_overview.html'),
        }
        
        for label, path in countdown_templates.items():
            with open(path, 'r') as f:
                content = f.read()
            has_countdown = 'timer_countdown_js' in content or 'remaining' in content or 'setInterval(tick' in content
            if label == 'tournament_overview':
                has_countdown = all(marker in content for marker in ('function tickTimers()', 'Date.now()', 'timer.dataset.timerDeadline', 'window.setInterval(tickTimers, 1000)'))
            test(f"{label} has countdown JS", has_countdown, "no countdown JS found")
        
        # ─── 6. match_detail.html still has its original timer ───
        print("\n=== 6. Original match_detail timer preserved ===")
        md_path = str(ROOT / 'templates/matches/match_detail.html')
        with open(md_path, 'r') as f:
            md_content = f.read()
        test("match_detail.html still has timer", 'time_remaining' in md_content or 'countdown' in md_content.lower(),
             "original timer may have been removed")
        
        
