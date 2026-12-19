"""Prepare card data only for the already-paginated court complexes."""
from django.db.models import Avg, Count, Prefetch, prefetch_related_objects

from .models import CourtComplex, CourtComplexPhoto, CourtComplexRating


def prepare_court_cards(complexes):
    if not complexes:
        return
    ids = [complex_.pk for complex_ in complexes]
    ratings = {
        row["court_complex_id"]: (row["average"], row["reviews"])
        for row in CourtComplexRating.objects.filter(court_complex_id__in=ids)
        .order_by().values("court_complex_id")
        .annotate(average=Avg("stars"), reviews=Count("pk"))
    }
    court_counts = dict(
        CourtComplex.courts.through.objects.filter(courtcomplex_id__in=ids)
        .order_by().values("courtcomplex_id").annotate(total=Count("court_id"))
        .values_list("courtcomplex_id", "total")
    )
    # Existing cover ordering, with a deterministic tie-breaker. A sliced
    # prefetch returns at most one photo per parent, even for large archives.
    prefetch_related_objects(complexes, Prefetch(
        "photos",
        queryset=CourtComplexPhoto.objects.order_by("-is_cover", "uploaded_at", "pk")[:1],
        to_attr="directory_photos",
    ))
    for complex_ in complexes:
        average, reviews = ratings.get(complex_.pk, (0.0, 0))
        complex_.directory_average_rating = average
        complex_.directory_rating_count = reviews
        complex_.directory_court_count = court_counts.get(complex_.pk, 0)
        complex_.directory_cover = complex_.directory_photos[0] if complex_.directory_photos else None
        # Preserve half-star thresholds without repeatedly evaluating model
        # methods or relying on Django's integer-coercing template add filter.
        complex_.directory_stars = [
            "fas fa-star" if n <= average else
            "fas fa-star-half-alt" if n <= average + 0.5 else "far fa-star"
            for n in range(1, 6)
        ]
