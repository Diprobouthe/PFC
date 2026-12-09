"""Owner-authorized General Purpose support. No cash, generic transfers or mint."""
import uuid
from decimal import Decimal
from django.db import transaction
from django.db.models import Q, Sum, Count
from django.utils import timezone
from teams.models import Player
from .integration import pilot_config, _eligible
from .models import Sponsor, SponsorGrant, LedgerEntry, LedgerTransaction, Wallet
from .partner_access import require_owner_access
from .services import (EconomyError, EventConflict, _amount, _lock_issuer, _post,
                       player_wallet, sponsor_wallet, UNITS_PER_CREDIT)


@transaction.atomic
def grant_player(*, access_id, version, owner_version, grant_id, player_id, units):
    access = require_owner_access(access_id, version, owner_version, lock=True)
    if not access.player_sponsorship_enabled:
        raise EconomyError("Player sponsorship is not enabled for this partner")
    units = _amount(units)
    try:
        reference = uuid.UUID(str(grant_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise EconomyError("Invalid sponsorship reference") from exc
    if type(player_id) is not int or not _eligible(pilot_config(), player_id, timezone.now()) or not Player.objects.filter(pk=player_id).exists():
        raise EconomyError("Select an eligible player")
    _lock_issuer()
    prior = SponsorGrant.objects.filter(pk=reference).first()
    if prior:
        if (prior.sponsor_id, prior.player_id, prior.units, prior.purpose) != (
                access.sponsor_id, player_id, units, SponsorGrant.Purpose.GENERAL):
            raise EventConflict("Sponsorship reference already used")
        if not LedgerTransaction.objects.filter(event_key=f"sponsor:grant:{reference}").exists():
            raise EconomyError("Incomplete sponsorship record")
        return prior
    grant = SponsorGrant.objects.create(id=reference, sponsor_id=access.sponsor_id,
                                       player_id=player_id, units=units)
    _post(event_key=f"sponsor:grant:{grant.pk}", kind=LedgerTransaction.Kind.TRANSFER,
          reason="sponsor_player_grant", source_type="sponsor_grant", source_id=grant.pk,
          changes=[(sponsor_wallet(access.sponsor_id), -units), (player_wallet(player_id), units)])
    return grant


def cb(units):
    return Decimal(units or 0) / UNITS_PER_CREDIT


def impact_rows():
    """Only cumulative contributions, never other sponsors' private balances or recipients."""
    rows = (Sponsor.objects.filter(is_active=True)
        .annotate(donated=Sum("wallet__entries__delta_units", filter=Q(wallet__entries__transaction__reason="treasury_contribution")),
                  sponsored=Sum("wallet__entries__delta_units", filter=Q(wallet__entries__transaction__reason="sponsor_player_grant")))
        .order_by("name", "pk"))
    return [{"name": s.name, "donated": cb(-(s.donated or 0)), "sponsored": cb(-(s.sponsored or 0)),
             "total": cb(-(s.donated or 0)-(s.sponsored or 0))} for s in rows]


def owner_wallet(sponsor_id):
    wallet = Wallet.objects.filter(sponsor_id=sponsor_id, kind=Wallet.Kind.SPONSOR).first()
    entries = LedgerEntry.objects.filter(wallet_id=wallet.pk) if wallet else LedgerEntry.objects.none()
    totals = entries.aggregate(
        earned=Sum("delta_units", filter=Q(transaction__reason="sponsor_delivery")),
        donated=Sum("delta_units", filter=Q(transaction__reason="treasury_contribution")),
        sponsored=Sum("delta_units", filter=Q(transaction__reason="sponsor_player_grant")))
    return {"wallet_balance": cb(wallet.balance_units if wallet else 0),
            "earned": cb(totals["earned"]), "donated": cb(-(totals["donated"] or 0)),
            "sponsored": cb(-(totals["sponsored"] or 0)),
            "recent_transactions": [{"amount": cb(e.delta_units), "reason": e.transaction.reason,
                "created_at": e.transaction.created_at} for e in entries.select_related("transaction")
                .order_by("-transaction__created_at", "-pk")[:30]],
            "recent_grants": [{"player": g.player.name, "amount": cb(g.units), "created_at": g.created_at}
                for g in SponsorGrant.objects.filter(sponsor_id=sponsor_id).select_related("player")
                .order_by("-created_at")[:20]]}
