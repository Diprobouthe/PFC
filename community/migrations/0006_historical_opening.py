from django.conf import settings
from django.db import migrations

def launch(apps, schema_editor):
    if getattr(settings, "COMMUNITY_HISTORICAL_LAUNCH", False):
        from community.historical_launch import bootstrap
        bootstrap(apps, schema_editor.connection.alias)

class Migration(migrations.Migration):
    dependencies = [("community", "0005_market_treasury")]
    operations = [migrations.RunPython(launch, migrations.RunPython.noop)]
