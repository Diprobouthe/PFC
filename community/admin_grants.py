"""Manual grants of non-redeemable CB; never edit a wallet balance directly."""
import uuid
from django.conf import settings
from django.db import transaction
from .market_services import is_manager, available_treasury_units
from .task_services import require_pilot
from .models import LedgerTransaction
from .services import (_amount, _lock_issuer, _post, player_wallet,
                       treasury_wallet, EconomyError, InsufficientFunds)


def can_grant(actor_id):
    try:
        allowed = {int(x.strip()) for x in getattr(settings, "COMMUNITY_CREDIT_GRANT_ADMIN_IDS", "").split(",") if x.strip()}
        return actor_id in allowed and is_manager(actor_id)
    except (ValueError, TypeError, AttributeError):
        return False


@transaction.atomic
def grant_credits(*, actor_id, player_id, grant_id, units, source, reason):
    if not can_grant(actor_id):
        raise EconomyError("Credit grant administrator authorization required")
    require_pilot(player_id)
    if actor_id == player_id:
        raise EconomyError("Administrators cannot grant CB to themselves")
    units = _amount(units)
    try:
        grant_id = uuid.UUID(str(grant_id))
    except (ValueError, TypeError, AttributeError):
        raise EconomyError("Invalid grant reference")
    reason = reason.strip()
    if not reason or len(reason) > 68:
        raise EconomyError("Grant reason required (maximum 68 characters)")
    if source not in {"treasury", "issuer"}:
        raise EconomyError("Invalid grant source")
    issuer = _lock_issuer()
    event_key = f"admin-grant:{grant_id}"
    existing = LedgerTransaction.objects.filter(event_key=event_key).exists()
    payer = treasury_wallet() if source == "treasury" else issuer
    if source == "treasury" and not existing and available_treasury_units(payer) < units:
        raise InsufficientFunds("Insufficient uncommitted treasury CB")
    return _post(
        event_key=event_key,
        kind=LedgerTransaction.Kind.TRANSFER if source == "treasury" else LedgerTransaction.Kind.MINT,
        reason=f"admin_grant:{reason}", source_type="admin_grant",
        source_id=f"{actor_id}:{grant_id}",
        changes=[(payer, -units), (player_wallet(player_id), units)],
    )
