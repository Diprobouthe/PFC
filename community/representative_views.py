from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from invites.views import _get_current_player
from . import representative_services
from .services import EconomyError


@never_cache
@csrf_protect
@require_POST
def respond(request, invitation_id):
    player = _get_current_player(request)
    if not player:
        return JsonResponse({"error": "Not authenticated"}, status=401)
    try:
        representative_services.respond(invitation_id=invitation_id, player_id=player.pk,
            action=request.POST.get("action"))
    except EconomyError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"ok": True})
