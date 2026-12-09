"""Voluntary CB contributions. No purchase, delivery, mint or cash movement."""
import uuid
from django.db import transaction
from django.db.models import Sum
from .models import Wallet, LedgerTransaction, LedgerEntry
from .services import (_amount, _lock_issuer, _post, player_wallet,
                       treasury_wallet, sponsor_wallet, EconomyError, UNITS_PER_CREDIT)
from .task_services import require_pilot
from .partner_access import require_owner_access


def _reference(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise EconomyError("Invalid contribution reference") from exc


@transaction.atomic
def contribute_player(*, player_id, contribution_id, units):
    require_pilot(player_id)
    units = _amount(units)
    reference = _reference(contribution_id)
    _lock_issuer()
    return _post(event_key=f"treasury:contribution:{reference}",
                 kind=LedgerTransaction.Kind.TRANSFER, reason="treasury_contribution",
                 source_type="treasury_contribution", source_id=reference,
                 changes=[(player_wallet(player_id), -units), (treasury_wallet(), units)])


@transaction.atomic
def contribute_sponsor(*, access_id, version, owner_version, contribution_id, units):
    # Economic actions require the separate owner credential, not staff access.
    access = require_owner_access(access_id, version, owner_version, lock=True)
    units = _amount(units)
    reference = _reference(contribution_id)
    _lock_issuer()
    return _post(event_key=f"treasury:contribution:{reference}",
                 kind=LedgerTransaction.Kind.TRANSFER, reason="treasury_contribution",
                 source_type="treasury_contribution", source_id=reference,
                 changes=[(sponsor_wallet(access.sponsor_id), -units),
                          (treasury_wallet(), units)])


def treasury_context():
    from decimal import Decimal
    from .market_services import treasury_summary
    totals = treasury_summary()
    return {k: Decimal(totals[k]) / UNITS_PER_CREDIT
            for k in ("treasury", "pending", "available")}


def treasury_history():
    from decimal import Decimal
    entries = LedgerEntry.objects.filter(wallet__kind=Wallet.Kind.TREASURY).select_related(
        "transaction").order_by("-transaction__created_at", "-pk")[:50]
    # Do not expose private player or partner wallet data.
    return [{"amount": Decimal(entry.delta_units) / UNITS_PER_CREDIT,
             "reason": entry.transaction.reason,
             "kind": entry.transaction.get_kind_display(),
             "created_at": entry.transaction.created_at} for entry in entries]
