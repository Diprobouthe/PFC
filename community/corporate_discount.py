"""Monthly company-owned discount rights; no wallet, donation or ledger operation."""
from datetime import datetime, timezone as utc
from django.db import transaction
from django.utils import timezone
from .models import DiscountPass, DiscountPolicy, Sponsor
from .discount_redemption import require_gate
from .task_services import require_pilot
from .services import EconomyError


def month_window(now):
    current = now.astimezone(utc.utc)
    first = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = datetime(first.year + (first.month == 12), first.month % 12 + 1, 1, tzinfo=utc.utc)
    return first, end


@transaction.atomic
def claim(*, player_id, business_id):
    require_pilot(player_id)
    require_gate(lock=True, player_id=player_id, sponsor_id=business_id)
    business = Sponsor.objects.select_for_update().filter(pk=business_id, is_active=True,
        corporate_discount_enabled=True, messaging_representative_id=player_id).first()
    if not business:
        raise EconomyError("Corporate privilege unavailable")
    now = timezone.now()
    first, end = month_window(now)
    prior = DiscountPass.objects.filter(business=business, business_period=first.date()).first()
    if prior:
        return prior
    policy = DiscountPolicy.objects.filter(tier=business.corporate_discount_tier).first()
    if not policy or not policy.enabled:
        raise EconomyError("Corporate privilege tier is not available")
    return DiscountPass.objects.create(business=business, business_period=first.date(), policy=policy,
        tier=policy.tier, cost_units=0, duration_days=(end - first).days,
        max_uses=policy.max_uses, max_uses_per_partner=policy.max_uses_per_partner,
        issued_at=now, expires_at=end)
