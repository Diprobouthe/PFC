"""Manager-owned rollout; fail closed, and serialize changes with economic actions."""
from django.db import transaction
from django.utils import timezone
from teams.models import Player

from .integration import pilot_config
from .models import DiscountQR, DiscountRollout, DiscountRolloutEvent, Sponsor
from .services import EconomyError, require_enabled
from .task_services import require_pilot

Mode = DiscountRollout.Mode


def state(*, lock=False):
    if lock:
        # Migration seeds the singleton; get_or_create also handles an empty test DB.
        row, _ = DiscountRollout.objects.select_for_update().get_or_create(pk=1)
        return row
    return DiscountRollout.objects.filter(pk=1).first() or DiscountRollout()


def allowed(rollout, *, player_id=None, sponsor_id=None, internal=False):
    if rollout.mode == Mode.LIVE:
        return True
    if rollout.mode != Mode.TESTING:
        return False
    return ((player_id is None or player_id in rollout.player_ids) and
            (sponsor_id is None or sponsor_id in rollout.sponsor_ids) and
            (not internal or rollout.internal_testing))


def require_access(rollout, *, player_id=None, sponsor_id=None, internal=False):
    require_enabled()
    if not allowed(rollout, player_id=player_id, sponsor_id=sponsor_id, internal=internal):
        raise EconomyError("Privilege service is not available for this account")


def eligible_players():
    config = pilot_config()
    return Player.objects.filter(pk__in=config[0] if config else []).order_by("name", "pk")


def eligible_partners():
    return Sponsor.objects.filter(is_active=True, partner_access__isnull=False).exclude(
        partner_access__pin_hash="").order_by("name", "pk")


@transaction.atomic
def configure(*, actor_id, mode, player_ids, sponsor_ids, revision, internal_testing=False):
    from .market_services import require_manager
    require_enabled()
    require_pilot(actor_id)
    require_manager(actor_id)
    rollout = state(lock=True)
    if revision != rollout.revision:
        raise EconomyError("Settings changed. Reload before saving.")
    if type(internal_testing) is not bool:
        raise EconomyError("Invalid internal provider selection")
    if mode not in Mode.values:
        raise EconomyError("Invalid rollout mode")
    if any(type(x) is not int or x <= 0 for x in [*player_ids, *sponsor_ids]):
        raise EconomyError("Invalid testing participant")
    players, sponsors = sorted(set(player_ids)), sorted(set(sponsor_ids))
    if mode == Mode.TESTING:
        if not players or not (sponsors or internal_testing):
            raise EconomyError("Select at least one test player and one authorized partner")
        if (eligible_players().filter(pk__in=players).count() != len(players) or
                eligible_partners().filter(pk__in=sponsors).count() != len(sponsors)):
            raise EconomyError("A testing participant is no longer eligible")
    else:
        players, sponsors, internal_testing = [], [], False
    if (rollout.mode, rollout.player_ids, rollout.sponsor_ids, rollout.internal_testing) == (mode, players, sponsors, internal_testing):
        return rollout
    rollout.mode, rollout.player_ids, rollout.sponsor_ids = mode, players, sponsors
    rollout.internal_testing = internal_testing
    rollout.revision += 1
    rollout.changed_by_id = actor_id
    rollout.save()
    DiscountRolloutEvent.objects.create(revision=rollout.revision, mode=mode,
        player_ids=players, sponsor_ids=sponsors, internal_testing=internal_testing, actor_id=actor_id)
    # Outstanding QR cannot survive a rollout transition; no rights are consumed.
    DiscountQR.objects.filter(redeemed_at__isnull=True, invalidated_at__isnull=True).update(
        invalidated_at=timezone.now())
    return rollout
