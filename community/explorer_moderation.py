from datetime import timedelta
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .models import Sponsor, PlaceDiscovery, ExplorerDecision, SponsorAccess


@transaction.atomic
def decide(sponsor_id, *, approved, duration_days=30):
    sponsor = Sponsor.objects.select_for_update().get(pk=sponsor_id)
    if ExplorerDecision.objects.filter(sponsor=sponsor).exists():
        raise ValidationError("This place already has an editorial decision.")
    first = PlaceDiscovery.objects.filter(sponsor=sponsor, proposed_at__isnull=False).order_by("proposed_at", "pk").first()
    if first is None:
        raise ValidationError("No community proposal.")
    if (sponsor.is_active or sponsor.discoverable or sponsor.pick_expires_at
        or sponsor.presence_enabled or sponsor.corporate_discount_enabled
        or sponsor.messaging_representative_id
        or SponsorAccess.objects.filter(sponsor=sponsor).exists()):
        raise ValidationError("Only unpublished Explorer places can be moderated.")
    if approved:
        sponsor.discoverable = True
        sponsor.pick_expires_at = timezone.now() + timedelta(days=duration_days)
        sponsor.full_clean()
        sponsor.save(update_fields=["discoverable", "pick_expires_at", "updated_at"])
    return ExplorerDecision.objects.create(sponsor=sponsor, discovery=first, approved=approved)
