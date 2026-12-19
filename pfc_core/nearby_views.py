"""Shared request boundary for public geographic discovery."""
import json
from django.http import JsonResponse
from .geography import nearby_discovery, valid_coordinates


def discovery_response(request, queryset, radii, decorate, *, fields=()):
    """Only coarse positions and offered radii are accepted; no persistence."""
    if len(request.body) > 2048:
        return JsonResponse({"ok": False}, status=400)
    try:
        data = json.loads(request.body)
        lat, lon = float(data["latitude"]), float(data["longitude"])
        radius = float(data["radius"])
        if not valid_coordinates(lat, lon) or radius not in radii:
            raise ValueError
        if abs(lat - round(lat, 2)) > 1e-9 or abs(lon - round(lon, 2)) > 1e-9:
            raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError):
        return JsonResponse({"ok": False}, status=400)
    rows, truncated = nearby_discovery(queryset, lat, lon, radius * 1000, fields=fields)
    decorate(rows)
    return JsonResponse({"ok": True, "venues": rows, "truncated": truncated})
