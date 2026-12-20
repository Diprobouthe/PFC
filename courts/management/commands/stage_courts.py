"""Read reviewed provider-neutral CSV; dry-run unless explicitly applied."""
import csv
from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from courts.import_csv import stage_csv


class Command(BaseCommand):
    help = "Validate/stage reviewed court CSV; no live venues are created."

    def add_arguments(self, parser):
        parser.add_argument("csv_file")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        try:
            with open(options["csv_file"], encoding="utf-8-sig", newline="") as stream:
                created, existing = stage_csv(stream, apply=options["apply"])
        except (OSError, UnicodeError, csv.Error, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{'STAGED' if options['apply'] else 'DRY RUN'}: {created} new, {existing} unchanged.")
