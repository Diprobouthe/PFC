"""Shared geographic candidate selection for presence and public discovery."""
from math import asin, cos, isfinite, pi, radians, sin, sqrt, degrees
from django.db.models import F, FloatField, Q, Value
from django.db.models.functions import Cast, Cos, Power, Radians, Sin

EARTH_RADIUS_METRES = 6_371_000
WORLD_RADIUS_METRES = pi * EARTH_RADIUS_METRES
DISCOVERY_GRID_MARGIN_METRES = 800  # max rounding error of 0.01-degree grid
DISCOVERY_LIMIT = 200
BOUND_EPSILON_DEGREES = 0.000002  # widen outwards at decimal boundaries


def valid_coordinates(latitude, longitude):
    return (isfinite(latitude) and isfinite(longitude)
            and -90 <= latitude <= 90 and -180 <= longitude <= 180)


def distance_metres(latitude_a, longitude_a, latitude_b, longitude_b):
    """Great-circle distance; clamp numerical error at antipodal points."""
    lat_delta = radians(latitude_b - latitude_a)
    lon_delta = radians(longitude_b - longitude_a)
    h = (sin(lat_delta / 2) ** 2
         + cos(radians(latitude_a)) * cos(radians(latitude_b)) * sin(lon_delta / 2) ** 2)
    return 2 * EARTH_RADIUS_METRES * asin(sqrt(max(0.0, min(1.0, h))))


def valid_coordinate_rows(qs):
    return qs.filter(latitude__range=(-90, 90), longitude__range=(-180, 180))


def geographic_candidates(qs, latitude, longitude, radius_metres):
    """Lazy indexed spherical bounding box, NOT a final distance check.

    Longitude wraps at the date line; circles touching a pole must allow
    every longitude. Never exclude an exact-radius candidate prematurely.
    """
    if not valid_coordinates(latitude, longitude) or radius_metres < 0:
        return qs.none()
    if not isfinite(radius_metres):
        return valid_coordinate_rows(qs) if radius_metres > 0 else qs.none()
    qs = valid_coordinate_rows(qs)
    angular = min(pi, radius_metres / EARTH_RADIUS_METRES)
    lat_span = degrees(angular) + BOUND_EPSILON_DEGREES
    south, north = max(-90, latitude - lat_span), min(90, latitude + lat_span)
    qs = qs.filter(latitude__range=(south, north))
    if south <= -90 or north >= 90:
        return qs
    ratio = sin(angular) / cos(radians(latitude))
    lon_span = degrees(asin(max(-1.0, min(1.0, ratio)))) + BOUND_EPSILON_DEGREES
    west, east = longitude - lon_span, longitude + lon_span
    if west <= -180:
        return qs.filter(Q(longitude__gte=west + 360) | Q(longitude__lte=east))
    if east >= 180:
        return qs.filter(Q(longitude__gte=west) | Q(longitude__lte=east - 360))
    return qs.filter(longitude__range=(west, east))


def _ranked_candidates(qs, lat, lon, radius, fields):
    """Rank and bound rows in SQL, before loading them into the application."""
    latitude = Cast(F("latitude"), FloatField())
    longitude = Cast(F("longitude"), FloatField())
    h = (
        Power(Sin(Radians((latitude - Value(lat)) / Value(2.0))), Value(2.0))
        + Value(cos(radians(lat))) * Cos(Radians(latitude))
        * Power(Sin(Radians((longitude - Value(lon)) / Value(2.0))), Value(2.0))
    )
    threshold = sin(min(pi, radius / EARTH_RADIUS_METRES) / 2) ** 2
    return list(
        geographic_candidates(qs, lat, lon, radius)
        .annotate(geo_h=h).filter(geo_h__lte=threshold + 1e-12)
        .order_by("geo_h", "pk")
        .values("id", "name", "latitude", "longitude", "geo_h", *fields)[:DISCOVERY_LIMIT + 1]
    )


def local_discovery(qs, latitude, longitude, radius_metres, *, fields=()):
    """Bounded local candidates around a coarse centre; never expand globally.

    Include the grid rounding margin so an exact on-device proximity test
    cannot miss a venue at a tile edge. A dense result is explicitly truncated.
    """
    rows = _ranked_candidates(
        qs, latitude, longitude, radius_metres + DISCOVERY_GRID_MARGIN_METRES, fields,
    )
    truncated = len(rows) > DISCOVERY_LIMIT
    rows = rows[:DISCOVERY_LIMIT]
    for row in rows:
        row.pop("geo_h")
        row["latitude"] = float(row["latitude"])
        row["longitude"] = float(row["longitude"])
    return rows, truncated


def nearby_discovery(qs, latitude, longitude, radius_metres, *, fields=()):
    """Bounded public candidates around a coarse search centre.

    Expand only when the local region is empty. Include the rounding margin
    on both sides of the nearest-centre distance so the browser can choose
    using its exact location. Dense results are explicitly marked truncated.
    """
    lat, lon = round(latitude, 2), round(longitude, 2)
    radius = min(WORLD_RADIUS_METRES, radius_metres + DISCOVERY_GRID_MARGIN_METRES)
    while True:
        rows = _ranked_candidates(qs, lat, lon, radius, fields)
        if rows or radius >= WORLD_RADIUS_METRES:
            break
        if radius == radius_metres + DISCOVERY_GRID_MARGIN_METRES and not valid_coordinate_rows(qs).exists():
            break
        radius = min(WORLD_RADIUS_METRES, radius * 2)
    if rows:
        closest = 2 * EARTH_RADIUS_METRES * asin(sqrt(max(0.0, min(1.0, rows[0]["geo_h"]))))
        needed = min(WORLD_RADIUS_METRES, max(
            radius_metres + DISCOVERY_GRID_MARGIN_METRES,
            closest + 2 * DISCOVERY_GRID_MARGIN_METRES,
        ))
        if abs(needed - radius) > 0.001:
            rows = _ranked_candidates(qs, lat, lon, needed, fields)
    truncated = len(rows) > DISCOVERY_LIMIT
    rows = rows[:DISCOVERY_LIMIT]
    for row in rows:
        row.pop("geo_h")
        row["latitude"] = float(row["latitude"])
        row["longitude"] = float(row["longitude"])
    return rows, truncated
