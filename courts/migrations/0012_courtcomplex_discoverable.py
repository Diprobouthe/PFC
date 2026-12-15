from django.db import migrations, models


def enable_existing_public_venues(apps, schema_editor):
    CourtComplex = apps.get_model("courts", "CourtComplex")
    # Verified existing physical venues; no blanket opt-in for lab/virtual sites.
    CourtComplex.objects.filter(name__in=[
        "PEDION AREOS COURTS",
        "Plovdiv  Petanque Club courts",
        "ΓΗΠΕΔΑ PETANCOLIQUES",
        "ΓΗΠΕΔΑ ΙΩΑΝΝΙΝΩΝ",
        "Πράσινου Λόφου",
    ], latitude__range=(-90, 90), longitude__range=(-180, 180)).update(discoverable=True)


class Migration(migrations.Migration):
    dependencies = [("courts", "0011_courtcomplex_gps_coordinates")]
    operations = [
        migrations.AddField(
            model_name="courtcomplex", name="discoverable",
            field=models.BooleanField(default=False,
                help_text="Show this real venue in public nearby-court search (requires valid coordinates)."),
        ),
        migrations.RunPython(enable_existing_public_venues, migrations.RunPython.noop),
    ]
