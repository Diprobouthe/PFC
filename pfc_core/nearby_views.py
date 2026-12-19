"""Shared request boundary for public geographic discovery."""
import json
from django.http import JsonResponse
from .geography import nearby_discovery, valid_coordinates


def coarse_coordinates(data):
    """Validate the shared 0.01-degree discovery grid at the request boundary."""
    if isinstance(data["latitude"], bool) or isinstance(data["longitude"], bool):
        raise ValueError
    lat, lon = float(data["latitude"]), float(data["longitude"])
    if not valid_coordinates(lat, lon):
        raise ValueError
    if abs(lat - round(lat, 2)) > 1e-9 or abs(lon - round(lon, 2)) > 1e-9:
        raise ValueError
    return round(lat, 2), round(lon, 2)


def discovery_response(request, queryset, radii, decorate, *, fields=()):
    """Only coarse positions and offered radii are accepted; no persistence."""
    if len(request.body) > 2048:
        return JsonResponse({"ok": False}, status=400)
    try:
        data = json.loads(request.body)
        lat, lon = coarse_coordinates(data)
        radius = float(data["radius"])
        if radius not in radii:
            raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError):
        return JsonResponse({"ok": False}, status=400)
    rows, truncated = nearby_discovery(queryset, lat, lon, radius * 1000, fields=fields)
    decorate(rows)
    return JsonResponse({"ok": True, "venues": rows, "truncated": truncated})
