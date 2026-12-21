"""Small, scoped credential for a shop, independent of Player authentication."""
from datetime import timedelta
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone
from .models import SponsorAccess
from .services import EconomyError, require_enabled

SESSION_KEY = "community_partner_access_v1"
SESSION_SECONDS = 12 * 60 * 60
OWNER_SESSION_KEY = "community_partner_owner_v1"
OWNER_SESSION_SECONDS = 15 * 60
MAX_FAILURES = 5
LOCK_MINUTES = 15


@transaction.atomic
def configure_access(sponsor, *, pin="", revoke=False, invalidate=False,
                     owner_pin="", revoke_owner=False, player_sponsorship_enabled=None):
    """Call from authorized admin only. Never return or store the raw PIN."""
    access = SponsorAccess.objects.select_for_update().filter(sponsor=sponsor).first()
    if not access:
        if not pin:
            return
        access = SponsorAccess(sponsor=sponsor)
    if owner_pin and (owner_pin == pin or
            (not pin and access.pin_hash and check_password(owner_pin, access.pin_hash))):
        raise EconomyError("Staff and Owner PINs must be different")
    if pin and not owner_pin and access.owner_pin_hash and check_password(pin, access.owner_pin_hash):
        raise EconomyError("Staff and Owner PINs must be different")
    if pin:
        access.pin_hash = make_password(pin)
    elif revoke:
        access.pin_hash = ""
    if pin or revoke or invalidate:
        access.version += 1
        access.failed_attempts = 0
        access.locked_until = None
    if owner_pin:
        access.owner_pin_hash = make_password(owner_pin)
    elif revoke_owner:
        access.owner_pin_hash = ""
    if owner_pin or revoke_owner or revoke or invalidate:
        access.owner_version += 1
        access.owner_failed_attempts = 0
        access.owner_locked_until = None
    if player_sponsorship_enabled is not None:
        access.player_sponsorship_enabled = bool(player_sponsorship_enabled)
    # Revocation fails closed. Re-provisioning a PIN does not silently re-enable grants.
    if revoke or revoke_owner or not access.owner_pin_hash or not access.pin_hash:
        access.player_sponsorship_enabled = False
    access.save()
    if revoke or revoke_owner or invalidate:
        from .models import Sponsor
        from .representative_services import clear_pending, change_representative
        current = Sponsor.objects.select_for_update().get(pk=sponsor.pk)
        now = timezone.now()
        clear_pending(current.pk, now)
        change_representative(current, None, now)


@transaction.atomic
def authenticate_partner(link_id, pin):
    require_enabled()
    access = SponsorAccess.objects.select_for_update().filter(link_id=link_id).first()
    if not access or not access.sponsor.is_active or not access.pin_hash:
        return None
    now = timezone.now()
    if access.locked_until and access.locked_until > now:
        return None
    if access.locked_until:
        access.failed_attempts = 0
        access.locked_until = None
    if not isinstance(pin, str) or len(pin) != 8 or not pin.isascii() or not pin.isdigit() or not check_password(pin, access.pin_hash):
        access.failed_attempts += 1
        if access.failed_attempts >= MAX_FAILURES:
            access.locked_until = now + timedelta(minutes=LOCK_MINUTES)
        access.save(update_fields=["failed_attempts", "locked_until"])
        return None
    access.failed_attempts = 0
    access.locked_until = None
    access.save(update_fields=["failed_attempts", "locked_until"])
    return access


def session_matches(session, access):
    data = session.get(SESSION_KEY)
    return (isinstance(data, dict) and data.get("link") == str(access.link_id)
            and data.get("version") == access.version
            and isinstance(data.get("expires"), (int, float))
            and data["expires"] > timezone.now().timestamp()
            and access.sponsor.is_active and bool(access.pin_hash))


def grant_session(request, access):
    request.session.cycle_key()
    request.session.pop(OWNER_SESSION_KEY, None)
    request.session[SESSION_KEY] = {"link": str(access.link_id), "version": access.version,
        "expires": timezone.now().timestamp() + SESSION_SECONDS}


def require_partner_access(access_id, version, *, lock=False):
    require_enabled()
    qs = SponsorAccess.objects
    if lock:
        qs = qs.select_for_update()
    access = qs.filter(pk=access_id, version=version).first()
    if not access or not access.pin_hash or not access.sponsor.is_active:
        raise EconomyError("Partner access is no longer authorized")
    return access


@transaction.atomic
def authenticate_owner(link_id, pin):
    require_enabled()
    access = SponsorAccess.objects.select_for_update().filter(link_id=link_id).first()
    if not access or not access.sponsor.is_active or not access.pin_hash or not access.owner_pin_hash:
        return None
    now = timezone.now()
    if access.owner_locked_until and access.owner_locked_until > now:
        return None
    if access.owner_locked_until:
        access.owner_failed_attempts = 0
        access.owner_locked_until = None
    if not isinstance(pin, str) or len(pin) != 8 or not pin.isascii() or not pin.isdigit() or not check_password(pin, access.owner_pin_hash):
        access.owner_failed_attempts += 1
        if access.owner_failed_attempts >= MAX_FAILURES:
            access.owner_locked_until = now + timedelta(minutes=LOCK_MINUTES)
        access.save(update_fields=["owner_failed_attempts", "owner_locked_until"])
        return None
    access.owner_failed_attempts = 0
    access.owner_locked_until = None
    access.save(update_fields=["owner_failed_attempts", "owner_locked_until"])
    return access


def owner_matches(session, access):
    data = session.get(OWNER_SESSION_KEY)
    return (session_matches(session, access) and bool(access.owner_pin_hash)
            and isinstance(data, dict) and data.get("link") == str(access.link_id)
            and data.get("version") == access.owner_version
            and isinstance(data.get("expires"), (int, float))
            and data["expires"] > timezone.now().timestamp())


def grant_owner_session(request, access):
    if not session_matches(request.session, access):
        raise EconomyError("Sign in to the partner desk first")
    request.session.cycle_key()
    request.session[OWNER_SESSION_KEY] = {"link": str(access.link_id), "version": access.owner_version,
        "expires": timezone.now().timestamp() + OWNER_SESSION_SECONDS}


def require_owner_access(access_id, version, owner_version, *, lock=False):
    access = require_partner_access(access_id, version, lock=lock)
    if not access.owner_pin_hash or access.owner_version != owner_version:
        raise EconomyError("Owner access is no longer authorized")
    return access
