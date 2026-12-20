"""Preview or publish explicit staged candidate IDs; never auto-enable play."""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from courts.import_publication import publish_candidates


class Command(BaseCommand):
    help = "Preview publication of reviewed staged candidate IDs. Use --apply to publish."

    def add_arguments(self, parser):
        parser.add_argument("candidate_ids", nargs="+", type=int)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        try:
            results = publish_candidates(options["candidate_ids"], apply=options["apply"])
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc
        for row in results:
            self.stdout.write(f"{row.candidate_id}\t{row.status}\t{row.name}\t{row.detail}")
