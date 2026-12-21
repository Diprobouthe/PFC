"""The optional economy adapter to the existing Scenario creator."""
from decimal import Decimal
import uuid
from django import forms
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from invites.views import _get_current_player
from .integration import pilot_config, _eligible
from .models import MarketOffer, Wallet
from .market_services import is_manager, treasury_summary
from .services import EconomyError, UNITS_PER_CREDIT


class PrizeForm(forms.Form):
    prize_funding = forms.ChoiceField(choices=[("free", "Free"), ("wallet", "My Wallet"), ("treasury", "Community Treasury")])
    prize_pool = forms.DecimalField(required=False, min_value=Decimal(0), max_digits=12, decimal_places=3)
    entry_fee = forms.DecimalField(required=False, min_value=Decimal(0), max_digits=12, decimal_places=3)
    participation_guarantee = forms.DecimalField(required=False, min_value=Decimal(0), max_digits=12, decimal_places=3)
    prize_offer = forms.CharField(required=False, max_length=100)


def _player(request):
    config = pilot_config()
    if not config:
        return None
    player = _get_current_player(request)
    return player if player and _eligible(config, player.pk, timezone.now()) else None


def context(request):
    player = _player(request)
    if not player:
        return {}
    balance = Wallet.objects.filter(player=player).values_list("balance_units", flat=True).first() or 0
    manager = is_manager(player.pk)
    offers = MarketOffer.objects.filter(
        sponsor__is_active=True, is_active=True, available_quantity__gt=0, cb_purchase_enabled=True,
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())).select_related("sponsor")
    return {"prize_economy": True,
            "prize_wallet_balance": Decimal(balance) / UNITS_PER_CREDIT,
            "prize_manager": manager,
            "prize_treasury_balance": Decimal(treasury_summary()["available"]) / UNITS_PER_CREDIT if manager else None,
            "prize_offers": [{"value": str(o.pk)+"|"+o.updated_at.isoformat(),
                              "title": o.title, "sponsor": o.sponsor.name,
                              "price": Decimal(o.price_units) / UNITS_PER_CREDIT} for o in offers]}


def parse(request):
    player = _player(request)
    if player is None:
        raise EconomyError("Sign in with an eligible Community Wallet first")
    form = PrizeForm(request.POST)
    if not form.is_valid():
        raise EconomyError("Choose valid prize funding and CB amount")
    data = form.cleaned_data
    mode = data["prize_funding"]
    if mode == "treasury" and not is_manager(player.pk):
        raise EconomyError("Community treasury authorization required")
    offer_id, revision = None, None
    if data["prize_offer"]:
        try:
            identifier, raw_revision = data["prize_offer"].split("|", 1)
            offer_id, revision = uuid.UUID(identifier), parse_datetime(raw_revision)
            if revision is None or timezone.is_naive(revision):
                raise ValueError
        except (ValueError, TypeError):
            raise EconomyError("Invalid sponsor prize selection")
    units = int((data["prize_pool"] or Decimal(0)) * UNITS_PER_CREDIT)
    fee_units = int((data["entry_fee"] or Decimal(0)) * UNITS_PER_CREDIT)
    guarantee_units = int((data["participation_guarantee"] or Decimal(0)) * UNITS_PER_CREDIT)
    if fee_units and guarantee_units:
        raise EconomyError("Choose either an Entry Fee or a Participation Guarantee, not both")
    if mode == "free" and (units or offer_id):
        raise EconomyError("Choose a funding source for prizes")
    if mode != "free" and units == 0 and not offer_id:
        raise EconomyError("Enter a prize budget or choose a sponsor prize")
    return dict(actor_id=player.pk, funding=mode, pool_units=units,
                offer_id=offer_id, offer_revision=revision, fee_units=fee_units, guarantee_units=guarantee_units)
