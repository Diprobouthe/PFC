"""Bounded read-only SMART privilege hints; redemption remains authoritative."""
from collections import Counter
from django.utils import timezone
from community import discount_rollout
from community.integration import pilot_config, _eligible
from community.discount_services import active_passes, redeemable_discount_offers
from community.models import DiscountPass, DiscountQR, RemoteDiscountRequest

def eligible_partners(player, ids):
    now = timezone.now()
    if not ids or not _eligible(pilot_config(), player.pk, now):
        return set()
    rollout = discount_rollout.state()
    if not discount_rollout.allowed(rollout, player_id=player.pk):
        return set()
    passes = list(active_passes(DiscountPass.objects.filter(player=player), now))
    if not passes:
        return set()
    pending = set(RemoteDiscountRequest.objects.filter(privilege__in=passes,
        status="pending", expires_at__gt=now).values_list("privilege_id", flat=True))
    uses = Counter(DiscountQR.objects.filter(privilege__in=passes, sponsor_id__in=ids,
        redeemed_at__isnull=False).values_list("privilege_id", "sponsor_id"))
    offers = redeemable_discount_offers(now, rollout=rollout).filter(sponsor_id__in=ids).values(
        "sponsor_id", "bronze_price", "silver_price", "gold_price")
    return {offer["sponsor_id"] for offer in offers
        if discount_rollout.allowed(rollout, player_id=player.pk, sponsor_id=offer["sponsor_id"])
        and any(p.pk not in pending and offer[p.tier+"_price"] is not None
            and (p.max_uses_per_partner is None or uses[p.pk, offer["sponsor_id"]] < p.max_uses_per_partner)
            for p in passes)}
