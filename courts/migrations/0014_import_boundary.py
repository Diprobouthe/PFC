from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("courts", "0013_geo_indexes")]
    operations = [
        migrations.AddField(
            model_name="courtcomplex", name="operational_enabled",
            field=models.BooleanField(default=True, help_text="Permit PFC play and presence. External catalogue records must opt in explicitly."),
        ),
        migrations.AddField(
            model_name="courtcomplex", name="community_rewards_enabled",
            field=models.BooleanField(default=True, help_text="Permit venue-dependent Community Benefits, independently of discovery."),
        ),
        migrations.CreateModel(
            name="CourtImportCandidate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(max_length=100)),
                ("external_id", models.CharField(max_length=200)),
                ("name", models.CharField(max_length=200)),
                ("latitude", models.DecimalField(max_digits=9, decimal_places=6)),
                ("longitude", models.DecimalField(max_digits=9, decimal_places=6)),
                ("timezone_name", models.CharField(max_length=100)),
                ("attribution", models.TextField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("source", "external_id"), name="courts_import_source_unique")]},
        ),
    ]
