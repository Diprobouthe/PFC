"""Lightweight authenticated entry point for isolated AI Coach PDF rendering."""
import logging
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from .models import Player

logger = logging.getLogger(__name__)
# The deployed PFC uses one Daphne process. Bound expensive rendering to one
# child at a time; ordinary HTTP and WebSocket traffic stays independent.
_render_slot = threading.BoundedSemaphore(1)
_admission = threading.BoundedSemaphore(2)  # one active, one waiting

def authorized_player(request, player_id):
    """Resolve and authorize a report subject before any expensive generation."""
    player = get_object_or_404(
        Player.objects.select_related('profile', 'team'),
        id=player_id
    )

    # Access control
    is_own = False

    # 1. Staff / superuser
    if hasattr(request, 'user') and request.user.is_authenticated and request.user.is_staff:
        is_own = True

    # 2. Codename-based session (primary login)
    if not is_own:
        session_codename = request.session.get('player_codename')
        if session_codename and request.session.get('session_active'):
            try:
                from friendly_games.models import PlayerCodename as _PC
                _pc = _PC.objects.get(codename=session_codename.upper())
                is_own = (_pc.player_id == player.id)
            except Exception:
                pass

    # 3. Legacy player_id session
    if not is_own:
        session_player_id = request.session.get('player_id')
        if session_player_id and int(session_player_id) == player.id:
            is_own = True

    if not is_own:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to access this player's AI Coach Report.")

    profile = getattr(player, 'profile', None)
    if profile is None:
        raise Http404("Player profile not found.")

    return player


def report_filename(player):
    return (f'PFC_AICoachReport_v2_{player.name.replace(" ", "_")}'
            f'_{timezone.now().strftime("%Y%m%d")}.pdf')


def _temporarily_unavailable():
    response = HttpResponse("Coach Report is busy. Please retry shortly.", status=503)
    response["Retry-After"] = "10"
    return response


def ai_coach_report(request, player_id):
    player = authorized_player(request, player_id)
    from community.service_pricing import service_applies
    from community.coach_report_views import paid_report, stored_report, is_own_subject
    # Existing staff access is retained; staff never spend a subject's wallet.
    if request.method == "GET" and request.GET.get("report"):
        return stored_report(request, player)
    if service_applies(player.pk) and is_own_subject(request, player):
        return paid_report(request, player, render_report)
    if request.method != "GET":
        return HttpResponse(status=405)
    return render_report(player)


def render_report(player):
    if not _admission.acquire(blocking=False):
        return _temporarily_unavailable()
    if not _render_slot.acquire(timeout=20):
        _admission.release()
        return _temporarily_unavailable()
    try:
        # Never pass credentials/session data to the child via argv.
        # The existing database configuration is inherited.
        env = os.environ.copy()
        env.update({
            "DJANGO_SETTINGS_MODULE": "pfc_core.settings",
            "TOURNAMENT_LINEUP_CLOCK_ENABLED": "false",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "MPLBACKEND": "Agg",
        })
        with tempfile.TemporaryDirectory(prefix="pfc-coach-") as workdir:
            target = Path(workdir) / "report.pdf"
            try:
                subprocess.run(
                    [sys.executable, "-m", "teams.coach_report_worker", str(player.pk), str(target)],
                    cwd=settings.BASE_DIR, env=env, timeout=60, check=True,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                if target.stat().st_size > 32 * 1024 * 1024:
                    raise ValueError("Report exceeds safe response size")
                pdf = target.read_bytes()
                if not pdf.startswith(b"%PDF-"):
                    raise ValueError("Invalid generated PDF")
            except (subprocess.SubprocessError, OSError, ValueError):
                logger.exception("Isolated Coach Report generation failed")
                return _temporarily_unavailable()
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{report_filename(player)}"'
        response["Cache-Control"] = "private, no-store"
        return response
    finally:
        _render_slot.release()
        _admission.release()
