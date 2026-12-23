from django.core.management.base import BaseCommand
from django.db.models import Count
from community.models import Sponsor


class Command(BaseCommand):
    help = "List published businesses requiring explicit single-category classification."

    def handle(self, *args, **options):
        conflicts = Sponsor.objects.filter(is_active=True, discoverable=True).annotate(
            category_count=Count("categories")).exclude(category_count=1)
        for business in conflicts:
            self.stdout.write(f"{business.pk}: {business.name} ({business.category_count})")
        self.stdout.write(f"Businesses requiring review: {conflicts.count()}")
