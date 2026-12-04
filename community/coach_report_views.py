import logging
import uuid
from decimal import Decimal
from django.http import Http404, HttpResponse
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from friendly_games.models import PlayerCodename
from .models import CoachReportPurchase as Purchase, Wallet
from .coach_purchases import begin_purchase, finish_purchase, expire_pending_purchases
from .service_pricing import coach_units
from .services import EconomyError, InsufficientFunds, UNITS_PER_CREDIT

logger = logging.getLogger(__name__)

def is_own_subject(request, player):
    code = request.session.get("player_codename")
    if code and request.session.get("session_active"):
        if PlayerCodename.objects.filter(codename=code.upper(), player_id=player.pk).exists():
            return True
    try:
        return int(request.session.get("player_id") or 0) == player.pk
    except (ValueError, TypeError):
        return False

def _download(row):
    if row.status != Purchase.Status.READY or not row.pdf:
        raise Http404
    response = HttpResponse(bytes(row.pdf), content_type="application/pdf")
    response["Content-Disposition"] = row.filename
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response

def stored_report(request, player):
    try:
        report_id = uuid.UUID(request.GET.get("report", ""))
    except (ValueError, TypeError, AttributeError):
        raise Http404
    # Outer view already applied the established subject access control.
    row = get_object_or_404(Purchase, pk=report_id, player_id=player.pk,
                            status=Purchase.Status.READY)
    return _download(row)

def _page(request, player, *, error="", status=200):
    units = coach_units()
    balance = Wallet.objects.filter(player_id=player.pk).values_list("balance_units", flat=True).first() or 0
    history = Purchase.objects.filter(player_id=player.pk, status=Purchase.Status.READY).values("pk", "created_at", "units").order_by("-created_at", "-pk")
    history = Paginator(history, 20).get_page(request.GET.get("page"))
    response = render(request, "community/coach_purchase.html", {
        "player": player, "request_id": uuid.uuid4(), "price_units": units,
        "price": Decimal(units)/UNITS_PER_CREDIT,
        "balance": Decimal(balance)/UNITS_PER_CREDIT, "affordable": balance >= units,
        "reports": history, "error": error,
    }, status=status)
    response["Cache-Control"] = "private, no-store"
    return response

@csrf_protect
@require_http_methods(["GET", "POST"])
def paid_report(request, player, renderer):
    expire_pending_purchases()
    if request.method == "GET":
        return _page(request, player)
    if request.POST.get("confirm") != "yes":
        return _page(request, player, error="Confirm the report price before generation.", status=400)
    try:
        units = int(request.POST.get("price_units", ""))
        row, created = begin_purchase(player.pk, request.POST.get("request_id"), units)
    except InsufficientFunds:
        return _page(request, player, error="Insufficient Chinese Boules. Earn CB to generate a new report.", status=402)
    except (EconomyError, ValueError, TypeError) as exc:
        return _page(request, player, error=str(exc), status=409)
    if not created:
        if row.status == Purchase.Status.READY:
            return _download(Purchase.objects.get(pk=row.pk))
        return _page(request, player, error="Report already requested. No additional CB charged.", status=409)
    try:
        response = renderer(player)
        if response.status_code == 200 and response.get("Content-Type") == "application/pdf":
            final = finish_purchase(row.pk, pdf=response.content, filename=response.get("Content-Disposition", "attachment; filename=coach.pdf"))
            if final == Purchase.Status.READY:
                return response
        else:
            finish_purchase(row.pk)
    except Exception:
        logger.exception("Paid Coach Report failed")
        try:
            finish_purchase(row.pk)
        except Exception:
            logger.exception("Could not refund report immediately; pending recovery will retry")
    status = Purchase.objects.filter(pk=row.pk).values_list("status", flat=True).first()
    if status == Purchase.Status.READY:
        return _download(Purchase.objects.get(pk=row.pk))
    message = ("Report generation failed. Your reserved CB have been returned."
               if status == Purchase.Status.FAILED else
               "Report generation interrupted. Your reserved CB are pending automatic recovery.")
    return _page(request, player, error=message, status=503)
