"""Small, safe presentation helpers for public business descriptions."""
import re

from django import template
from django.utils.html import escape, linebreaks
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def business_description(value):
    """Support **bold** and paragraphs; all supplied HTML remains escaped."""
    escaped = escape(str(value or ""))
    formatted = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", escaped)
    return mark_safe(linebreaks(formatted))
