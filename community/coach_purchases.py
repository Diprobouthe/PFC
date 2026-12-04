"""Paid Coach Report lifecycle; never hold a DB lock during PDF rendering."""
from datetime import timedelta
import uuid
from django.db import transaction
from django.utils import timezone
from teams.models import Player
from .models import CoachReportPurchase as Purchase
from .service_pricing import reserve_service, close_service, service_applies, coach_units
from .services import EconomyError

S = Purchase.Status

@transaction.atomic
def begin_purchase(player_id, request_id, quoted_units):
    if not service_applies(player_id):
        raise EconomyError("Coach purchase is not available")
    try:
        request_id = uuid.UUID(str(request_id))
    except (ValueError, TypeError, AttributeError):
        raise EconomyError("Invalid report purchase reference")
    # Serialize new purchases for a player, not the renderer itself.
    Player.objects.select_for_update().get(pk=player_id)
    prior = Purchase.objects.defer("pdf").filter(pk=request_id).first()
    if prior:
        if prior.player_id != player_id or prior.units != quoted_units:
            raise EconomyError("Invalid report purchase reference")
        return prior, False
    if quoted_units != coach_units():
        raise EconomyError("The report price changed. Review the current price.")
    if Purchase.objects.filter(player_id=player_id, status=S.PENDING).exists():
        raise EconomyError("A report is already being prepared. Please retry.")
    row = Purchase.objects.create(id=request_id, player_id=player_id, units=quoted_units)
    reserve_service("coach", row.pk, player_id, row.units)
    return row, True

@transaction.atomic
def finish_purchase(purchase_id, *, pdf=None, filename=""):
    row = Purchase.objects.select_for_update().defer("pdf").get(pk=purchase_id)
    if row.status != S.PENDING:
        return row.status
    valid = isinstance(pdf, bytes) and pdf.startswith(b"%PDF-") and len(pdf) <= 32*1024*1024
    close_service("coach", row.pk, refund=not valid)
    row.status = S.READY if valid else S.FAILED
    row.closed_at = timezone.now()
    row.filename = filename[:255] if valid else ""
    row.pdf = pdf if valid else None
    row.save(update_fields=["status", "closed_at", "filename", "pdf"])
    return row.status

def expire_pending_purchases(limit=30):
    """Refund interrupted workers; their max execution time is under 90 sec."""
    from django.conf import settings
    if not getattr(settings, "COMMUNITY_ECONOMY_ENABLED", False):
        return 0
    ids = list(Purchase.objects.filter(status=S.PENDING, created_at__lt=timezone.now()-timedelta(minutes=5))
               .order_by("created_at").values_list("pk", flat=True)[:limit])
    for pk in ids:
        finish_purchase(pk)
    return len(ids)
