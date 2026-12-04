"""Internal subprocess entry point; no HTTP route or external authorization."""
import os
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 3:
        raise SystemExit(2)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pfc_core.settings")
    os.environ["TOURNAMENT_LINEUP_CLOCK_ENABLED"] = "false"
    import django
    django.setup()
    from .models import Player
    from .views_ai_report import build_report_response
    player = Player.objects.select_related("profile", "team").get(pk=int(sys.argv[1]))
    response = build_report_response(player)
    Path(sys.argv[2]).write_bytes(response.content)


if __name__ == "__main__":
    main()
