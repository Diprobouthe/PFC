from datetime import datetime, timezone

from django.db import migrations


def seed(apps, schema_editor):
    apps.get_model("community", "RewardPolicy").objects.using(
        schema_editor.connection.alias
    ).get_or_create(version=1, defaults={
        "effective_at": datetime(2026, 12, 3, tzinfo=timezone.utc),
    })


class Migration(migrations.Migration):
    dependencies = [("community", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
