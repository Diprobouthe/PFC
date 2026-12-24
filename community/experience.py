"""Curated experience attributes; missing keys are unknown, not low scores."""
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

DIMENSIONS = (
    ("clean", _("Cleanliness")),
    ("speed", _("Speed of service")),
    ("value", _("Value for money")),
    ("quality", _("Product quality")),
    ("variety", _("Wide variety")),
    ("friendly", _("Friendly service")),
    ("quiet", _("Quiet surroundings")),
    ("social", _("Lively social atmosphere")),
    ("aesthetics", _("Aesthetics")),
    ("nature", _("Contact with nature")),
    ("innovation", _("Innovation and originality")),
    ("learn", _("Learning opportunities")),
    ("activities", _("Activity opportunities")),
    ("people", _("Meeting new people")),
    ("competition", _("Competitive challenges")),
    ("budget", _("Affordable options")),
    ("local", _("Local business")),
)
KEYS = frozenset(key for key, _label in DIMENSIONS)

def validate_experience(value):
    if not isinstance(value, dict) or any(
        key not in KEYS or type(score) is not int or score not in (1, 2, 3)
        for key, score in value.items()
    ):
        raise ValidationError(_("Invalid experience profile."))
