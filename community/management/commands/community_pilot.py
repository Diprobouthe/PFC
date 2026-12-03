"""Explicit bootstrap and targeted recovery. Never invoked by deploy."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from community.integration import PROCESSORS, pilot_config
from community.services import award_reward
from teams.models import Player


class Command(BaseCommand):
    help = "Initialize the configured pilot or replay one verified activity"

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["initialize", *PROCESSORS])
        parser.add_argument("--source-id")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        config = pilot_config()
        if not config or timezone.now() < config[1]:
            raise CommandError("Pilot is disabled, unconfigured, or not started")
        action = options["action"]
        if action == "initialize":
            ids = set(Player.objects.filter(pk__in=config[0]).values_list("pk", flat=True))
            if ids != config[0]:
                raise CommandError("Pilot roster contains unknown players")
            self.stdout.write(f"Pilot roster: {len(ids)} players")
            if options["apply"]:
                with transaction.atomic():
                    for player_id in sorted(ids):
                        award_reward(player_id=player_id, reward="initial",
                                     source_type="player", source_id=player_id)
                self.stdout.write(self.style.SUCCESS("Initial awards processed (idempotent)"))
        else:
            source = options["source_id"]
            if not source:
                raise CommandError("--source-id is required for replay")
            self.stdout.write(f"Replay {action}: {source}")
            if options["apply"]:
                PROCESSORS[action](source)
                self.stdout.write("Replay processed; inspect Ledger for eligible awards")
        if not options["apply"]:
            self.stdout.write("Dry run: no writes; add --apply to execute")
