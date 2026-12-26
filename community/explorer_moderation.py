from datetime import timedelta
from django.core.exceptions import ValidationError, PermissionDenied
from player_auth.models import PFCUser
from invites.models import Invitation
from django.db import transaction
from django.utils import timezone
from .models import Sponsor, PlaceDiscovery, ExplorerDecision, SponsorAccess
from .services import award_reward, EconomyError, active_policy
from .integration import pilot_config


def administrator_player(user):
    if not user.is_active or not user.is_superuser:
        raise PermissionDenied
    email = (user.email or "").strip()
    if not email:
        raise ValidationError("Administrator has no email.")
    accounts = list(PFCUser.objects.filter(email__iexact=email, is_active=True,
        player__isnull=False).select_related("player")[:2])
    if len(accounts) != 1:
        raise ValidationError("Administrator must have one matching active PFC player.")
    return accounts[0].player


@transaction.atomic
def decide(sponsor_id, *, approved, duration_days=30, administrator=None):
    sponsor = Sponsor.objects.select_for_update().get(pk=sponsor_id)
    if ExplorerDecision.objects.filter(sponsor=sponsor).exists():
        raise ValidationError("This place already has an editorial decision.")
    first = PlaceDiscovery.objects.filter(sponsor=sponsor, proposed_at__isnull=False).order_by("proposed_at", "pk").first()
    if first is None:
        raise ValidationError("No community proposal.")
    if (sponsor.is_active or sponsor.discoverable or sponsor.pick_expires_at
        or sponsor.presence_enabled or sponsor.corporate_discount_enabled
        or sponsor.messaging_representative_id
        or SponsorAccess.objects.filter(sponsor=sponsor).exists()):
        raise ValidationError("Only unpublished Explorer places can be moderated.")
    if approved:
        sponsor.discoverable = True
        sponsor.pick_expires_at = timezone.now() + timedelta(days=duration_days)
        sponsor.full_clean()
        sponsor.save(update_fields=["discoverable", "pick_expires_at", "updated_at"])
    decision = ExplorerDecision.objects.create(sponsor=sponsor, discovery=first, approved=approved)
    if approved and administrator is not None:
        sender = administrator_player(administrator)
        Invitation.objects.create(sender=sender, recipient=first.player,
            invite_type=Invitation.INVITE_TYPE_MESSAGE,
            message="Η ανακάλυψή σου εγκρίθηκε ως PFC Pick! Η ανταμοιβή σου εκκρεμεί.")
    return decision


@transaction.atomic
def settle_discovery(decision_id, *, administrator):
    administrator_player(administrator)
    decision = ExplorerDecision.objects.select_for_update().select_related("discovery").get(pk=decision_id)
    if not decision.approved:
        raise ValidationError("Only approved discoveries earn rewards.")
    player_id = decision.discovery.player_id
    config = pilot_config(player_id=player_id)
    if not config or player_id not in config[0] or decision.decided_at < config[1]:
        raise ValidationError("Player is not eligible for community rewards.")
    try:
        reward = award_reward(player_id=player_id, reward="explorer_discovery",
            source_type="explorer_decision", source_id=decision.pk, at=decision.decided_at)
    except EconomyError as exc:
        raise ValidationError(str(exc)) from exc
    if reward is None:
        raise ValidationError("Discovery reward is disabled by policy.")
    return reward
