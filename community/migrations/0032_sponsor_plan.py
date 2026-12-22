from django.db import migrations, models


def preserve_inventory_access(apps, schema_editor):
    Sponsor = apps.get_model("community", "Sponsor")
    InventoryItem = apps.get_model("community", "InventoryItem")
    db = schema_editor.connection.alias
    existing = InventoryItem.objects.using(db).exclude(sponsor_id=None).values("sponsor_id")
    Sponsor.objects.using(db).filter(pk__in=existing).update(plan="advanced")


class Migration(migrations.Migration):
    dependencies = [("community", "0031_sponsor_timezone_name")]
    operations = [
        migrations.AddField(
            model_name="sponsor",
            name="plan",
            field=models.CharField(choices=[("basic", "Basic"), ("advanced", "Advanced")],
                                   default="basic", max_length=8),
        ),
        migrations.RunPython(preserve_inventory_access, migrations.RunPython.noop),
    ]
