"""Business-controlled Messaging delegation; no wallet or player privilege changes."""
from datetime import timedelta
import logging
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from friendly_games.models import PlayerCodename
from teams.models import Player
from .models import Sponsor, SponsorAccess, RepresentativeInvitation, RemoteDiscountRequest, DiscountQR
from .partner_access import require_owner_access
from .services import EconomyError, require_enabled


def registered_players():
    return Player.objects.filter(pk__in=PlayerCodename.objects.values("player_id"))


def pending_invitations():
    return RepresentativeInvitation.objects.filter(
        status="pending", expires_at__gt=timezone.now(), sponsor__is_active=True,
        access_version=F("sponsor__partner_access__version"),
        owner_version=F("sponsor__partner_access__owner_version")
    ).exclude(sponsor__partner_access__pin_hash="").exclude(sponsor__partner_access__owner_pin_hash="")


def _notify(player_id):
    # The existing authenticated socket merely requests a fresh inbox snapshot.
    try:
        from invites.views import _push
        _push(f"player_{player_id}", "representative.changed", {})
    except Exception:
        logging.getLogger(__name__).exception("Could not refresh representative inbox")


def clear_pending(sponsor_id, now):
    pending = RepresentativeInvitation.objects.filter(sponsor_id=sponsor_id, status="pending")
    recipients = list(pending.values_list("player_id", flat=True))
    pending.update(status="cancelled", resolved_at=now)
    for player_id in recipients:
        transaction.on_commit(lambda player_id=player_id: _notify(player_id))


def change_representative(sponsor, player_id, now):
    """Caller holds access and sponsor locks. Old requests cannot be resurrected."""
    if sponsor.messaging_representative_id != player_id:
        RemoteDiscountRequest.objects.filter(sponsor=sponsor, status="pending").update(
            status="cancelled", resolved_at=now)
        DiscountQR.objects.filter(privilege__business=sponsor, invalidated_at__isnull=True,
            redeemed_at__isnull=True).update(invalidated_at=now)
        sponsor.messaging_representative_id = player_id
        sponsor.save(update_fields=["messaging_representative", "updated_at"])


@transaction.atomic
def owner_action(*, access_id, version, owner_version, action, player_id=None):
    access = require_owner_access(access_id, version, owner_version, lock=True)
    sponsor = Sponsor.objects.select_for_update().get(pk=access.sponsor_id)
    if not sponsor.is_active:
        raise EconomyError("Business is inactive")
    now = timezone.now()
    if action == "invite":
        if player_id == sponsor.messaging_representative_id or not registered_players().filter(pk=player_id).exists():
            raise EconomyError("Select a different registered PFC user")
        existing = pending_invitations().filter(sponsor=sponsor, player_id=player_id).first()
        if existing:
            return existing
        clear_pending(sponsor.pk, now)
        invitation = RepresentativeInvitation.objects.create(sponsor=sponsor, player_id=player_id,
            access_version=access.version, owner_version=access.owner_version, expires_at=now+timedelta(days=7))
        transaction.on_commit(lambda: _notify(player_id))
        return invitation
    if action not in ("revoke", "cancel"):
        raise EconomyError("Invalid representative action")
    clear_pending(sponsor.pk, now)
    if action == "revoke":
        change_representative(sponsor, None, now)


@transaction.atomic
def respond(*, invitation_id, player_id, action):
    require_enabled()
    if action not in ("accept", "decline"):
        raise EconomyError("Invalid authorization response")
    reference = RepresentativeInvitation.objects.filter(pk=invitation_id, player_id=player_id).first()
    if not reference:
        raise EconomyError("Authorization is not available")
    # Same access -> sponsor order as all business delegation and coupon actions.
    access = SponsorAccess.objects.select_for_update().filter(sponsor_id=reference.sponsor_id).first()
    sponsor = Sponsor.objects.select_for_update().get(pk=reference.sponsor_id)
    invitation = RepresentativeInvitation.objects.select_for_update().get(pk=invitation_id)
    now = timezone.now()
    if (invitation.status != "pending" or invitation.expires_at <= now or not sponsor.is_active
            or not access or not access.pin_hash or not access.owner_pin_hash
            or access.version != invitation.access_version or access.owner_version != invitation.owner_version):
        raise EconomyError("Authorization is no longer available")
    if action == "accept":
        change_representative(sponsor, player_id, now)
    invitation.status = "accepted" if action == "accept" else "declined"
    invitation.resolved_at = now
    invitation.save(update_fields=["status", "resolved_at"])
    transaction.on_commit(lambda: _notify(player_id))
    return invitation
