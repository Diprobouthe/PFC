from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from community.historical_launch import bootstrap

class Command(BaseCommand):
    help = "Explicit recovery for the approved historical opening; never changes an existing ledger."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        if not getattr(settings, "COMMUNITY_HISTORICAL_LAUNCH", False):
            raise CommandError("Historical launch is not configured")
        if not options["apply"]:
            self.stdout.write("Dry run: no writes; add --apply to initialize the frozen opening")
            return
        self.stdout.write("Opening created" if bootstrap(apps) else "Already initialized")
