"""Opt-in PFC service pricing; amounts are integer milli-CB."""
from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.db.models import Max, Q
from .integration import pilot_config, _eligible, _player_id
from .models import LedgerTransaction
from .services import (_amount, _lock_issuer, _post, player_wallet, treasury_wallet,
                       escrow_wallet, EconomyError, InsufficientFunds)

def enabled():
    return getattr(settings, "COMMUNITY_SERVICE_PRICING_ENABLED", False)

def practice_units():
    return _amount(settings.COMMUNITY_PRACTICE_DEPOSIT_UNITS)

def coach_units():
    return _amount(settings.COMMUNITY_COACH_REPORT_UNITS)

def eligible_player(codename):
    if not enabled() or not codename:
        return None
    pid = _player_id(codename)
    return pid if _eligible(pilot_config(), pid, timezone.now()) else None

def service_applies(player_id):
    return bool(enabled() and player_id and _eligible(pilot_config(), player_id, timezone.now()))

def _event_key(kind, source_id, action):
    return f"service:{kind}:{source_id}:{action}"

@transaction.atomic
def reserve_service(kind, source_id, player_id, units):
    if kind not in {"practice", "coach"}:
        raise EconomyError("Unknown PFC service")
    units = _amount(units)
    _lock_issuer()
    return _post(event_key=_event_key(kind, source_id, "reserve"),
                 kind=LedgerTransaction.Kind.RESERVE, reason=f"{kind}_deposit",
                 source_type=f"service_{kind}", source_id=source_id,
                 changes=[(player_wallet(player_id), -units),
                          (escrow_wallet(f"{kind}:{source_id}"), units)])

@transaction.atomic
def close_service(kind, source_id, *, refund):
    """Use frozen reservation amount; exactly one mutually exclusive terminal action."""
    _lock_issuer()
    reservation = LedgerTransaction.objects.filter(
        event_key=_event_key(kind, source_id, "reserve")).first()
    if reservation is None:
        return None
    prior = LedgerTransaction.objects.filter(
        event_key=_event_key(kind, source_id, "close")).first()
    if prior:
        return prior
    debit = reservation.entries.select_related("wallet").get(delta_units__lt=0)
    units = -debit.delta_units
    receiver = debit.wallet if refund else treasury_wallet()
    return _post(event_key=_event_key(kind, source_id, "close"),
                 kind=LedgerTransaction.Kind.REFUND if refund else LedgerTransaction.Kind.SETTLE,
                 reason=f"{kind}_{'refund' if refund else 'fee'}",
                 source_type=f"service_{kind}", source_id=source_id,
                 changes=[(escrow_wallet(f"{kind}:{source_id}"), -units), (receiver, units)])

def has_practice_deposit(session_id):
    return LedgerTransaction.objects.filter(event_key=_event_key("practice", session_id, "reserve")).exists()

@transaction.atomic
def expire_practice(session_id, *, now=None):
    """Only funded personal sessions expire; lock against shot and End mutations."""
    if not enabled():
        return False
    from practice.models import PracticeSession
    now = now or timezone.now()
    session = PracticeSession.objects.select_for_update().filter(pk=session_id, is_active=True).first()
    if not session or session.distance == "ing" or not has_practice_deposit(session.pk):
        return False
    last = session.shots.aggregate(latest=Max("timestamp"))["latest"] or session.started_at
    if last > now - timedelta(hours=settings.COMMUNITY_PRACTICE_IDLE_HOURS):
        return False
    close_service("practice", session.pk, refund=False)
    session.end_session()
    return True

def expire_stale_practices(limit=30):
    """Bounded, replayable cleanup; historical and ING sessions are untouched."""
    from practice.models import PracticeSession
    from django.db.models import Exists, OuterRef
    from django.db.models.functions import Cast
    from django.db.models import CharField
    if not enabled() or not getattr(settings, "COMMUNITY_ECONOMY_ENABLED", False):
        return 0
    cutoff = timezone.now() - timedelta(hours=settings.COMMUNITY_PRACTICE_IDLE_HOURS)
    funded = LedgerTransaction.objects.filter(source_type="service_practice", kind="reserve",
        source_id=Cast(OuterRef("pk"), output_field=CharField()))
    ids = list(PracticeSession.objects.filter(is_active=True, started_at__lte=cutoff)
        .exclude(distance="ing").annotate(funded=Exists(funded), last=Max("shots__timestamp"))
        .filter(funded=True).filter(Q(last__isnull=True) | Q(last__lte=cutoff))
        .order_by("started_at").values_list("pk", flat=True)[:limit])
    return sum(expire_practice(pk) for pk in ids)
