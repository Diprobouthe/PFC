"""Shared bounded, searchable public directory pages."""
from django.core.paginator import Paginator
from django.db.models import Q


DIRECTORY_QUERY_MAX_LENGTH = 120


def directory_context(request, queryset, *, search_fields, page_size):
    """Filter before pagination; keep deterministic ordering across equal names."""
    query = request.GET.get("q", "").strip()[:DIRECTORY_QUERY_MAX_LENGTH]
    if query:
        matches = Q()
        for field in search_fields:
            matches |= Q(**{f"{field}__icontains": query})
        queryset = queryset.filter(matches)
    page = Paginator(queryset.order_by("name", "pk"), page_size).get_page(
        request.GET.get("page")
    )
    # Materialize only the selected page, once. Never expose a global queryset
    # to the template or repeat related queries for each rendered row.
    page.object_list = list(page.object_list)
    return {
        "page_obj": page,
        "directory_query": query,
        "directory_query_max_length": DIRECTORY_QUERY_MAX_LENGTH,
    }
