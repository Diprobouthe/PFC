"""Compile the Greek gettext catalog at build time without system gettext."""
from pathlib import Path
import polib

root = Path(__file__).resolve().parent
catalog = root / "locale/el/LC_MESSAGES/django.po"
polib.pofile(str(catalog)).save_as_mofile(str(catalog.with_suffix(".mo")))
