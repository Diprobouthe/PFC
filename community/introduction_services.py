from django.db import transaction
from django.core.exceptions import ValidationError
from .models import Sponsor, PartnerIntroduction, LedgerTransaction
from invites.models import Invitation
from .partner_access import require_owner_access
from .representative_services import registered_players
from .services import EconomyError, award_reward
from .integration import pilot_config
from .explorer_moderation import administrator_player


@transaction.atomic
def confirm_introduction(*, access_id, version, owner_version, player_id):
    access = require_owner_access(access_id, version, owner_version, lock=True)
    sponsor = Sponsor.objects.select_for_update().get(pk=access.sponsor_id)
    if not sponsor.is_active or sponsor.pick_expires_at:
        raise EconomyError("An active partner is required.")
    if not registered_players().filter(pk=player_id).exists():
        raise EconomyError("Select a registered PFC user.")
    row, created = PartnerIntroduction.objects.get_or_create(sponsor=sponsor,
        defaults={"player_id": player_id})
    if not created and row.player_id != player_id:
        raise EconomyError("An introduction has already been confirmed.")
    return row


@transaction.atomic
def settle_introduction(introduction_id, *, administrator):
    sender = administrator_player(administrator)
    row = PartnerIntroduction.objects.select_for_update().get(pk=introduction_id)
    sponsor = Sponsor.objects.select_for_update().get(pk=row.sponsor_id)
    if not sponsor.is_active or sponsor.pick_expires_at:
        raise ValidationError("An active partner is required.")
    config = pilot_config(player_id=row.player_id)
    if not config or row.player_id not in config[0] or row.confirmed_at < config[1]:
        raise ValidationError("Player is not eligible for community rewards.")
    existing = LedgerTransaction.objects.filter(reason="partner_introduction",
        source_type="partner_introduction", source_id=str(row.pk)).exists()
    try:
        reward = award_reward(player_id=row.player_id, reward="partner_introduction",
            source_type="partner_introduction", source_id=row.pk, at=row.confirmed_at)
    except EconomyError as exc:
        raise ValidationError(str(exc)) from exc
    if reward is None:
        raise ValidationError("Introduction reward is disabled by policy.")
    if not existing:
        Invitation.objects.create(sender=sender, recipient=row.player,
            invite_type=Invitation.INVITE_TYPE_MESSAGE,
            message="Η σύσταση συνεργάτη εγκρίθηκε! Η ανταμοιβή σου πιστώθηκε στο Wallet.")
    return reward
