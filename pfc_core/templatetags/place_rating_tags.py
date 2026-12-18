from django import template

register = template.Library()


@register.filter
def star_icons(score):
    """Render a numeric rating on the common five-star scale."""
    icons = []
    for position in range(1, 6):
        if score >= position:
            icons.append("fas fa-star")
        elif score >= position - 0.5:
            icons.append("fas fa-star-half-alt")
        else:
            icons.append("far fa-star")
    return icons
