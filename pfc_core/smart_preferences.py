from django.utils.translation import gettext_lazy as _

GROUPS = (
    (_("What do you value in a place?"), (
        ("clean", _("Cleanliness")),
        ("speed", _("Speed of service")),
        ("value", _("Value for money")),
        ("quality", _("Product quality")),
        ("variety", _("Wide variety")),
        ("friendly", _("Friendly service")),
    )),
    (_("Where do you feel comfortable?"), (
        ("quiet", _("Quiet surroundings")),
        ("social", _("Lively social atmosphere")),
        ("aesthetics", _("Aesthetics")),
        ("nature", _("Contact with nature")),
    )),
    (_("What excites you?"), (
        ("discover", _("Discovering new places")),
        ("innovation", _("Innovation and originality")),
        ("learn", _("Learning new things")),
        ("activities", _("Trying new activities")),
        ("people", _("Meeting new people")),
        ("competition", _("Competitive challenges")),
    )),
    (_("What matters in everyday life?"), (
        ("distance", _("Short distance")),
        ("budget", _("Affordable options")),
        ("benefits", _("Using benefits")),
        ("local", _("Supporting local businesses")),
    )),
)
KEYS = frozenset(key for _, questions in GROUPS for key, _ in questions)
