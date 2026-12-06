"""Small, scoped credential for a shop, independent of Player authentication."""
from datetime import timedelta
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone
from .models import SponsorAccess
from .services import EconomyError, require_enabled

SESSION_KEY = "community_partner_access_v1"
SESSION_SECONDS = 12 * 60 * 60
MAX_FAILURES = 5
LOCK_MINUTES = 15


@transaction.atomic
def configure_access(sponsor, *, pin="", revoke=False, invalidate=False):
    """Call from authorized admin only. Never return or store the raw PIN."""
    access = SponsorAccess.objects.select_for_update().filter(sponsor=sponsor).first()
    if not access:
        if not pin:
            return
        access = SponsorAccess(sponsor=sponsor)
    if pin:
        access.pin_hash = make_password(pin)
    elif revoke:
        access.pin_hash = ""
    if pin or revoke or invalidate:
        access.version += 1
        access.failed_attempts = 0
        access.locked_until = None
        access.save()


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
