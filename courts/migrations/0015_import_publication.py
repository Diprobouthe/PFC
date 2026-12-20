from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("courts", "0014_import_boundary")]
    operations = [
        migrations.AddField(
            model_name="courtimportcandidate", name="published_complex",
            field=models.OneToOneField(blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT, related_name="import_source", to="courts.courtcomplex"),
        ),
        migrations.AddField(
            model_name="courtimportcandidate", name="published_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="courtcomplex", name="has_shadow_daytime",
            field=models.BooleanField(blank=True, default=False, null=True,
                help_text="Whether the complex has natural shade during daytime"),
        ),
        migrations.AlterField(
            model_name="courtcomplex", name="has_night_lighting",
            field=models.BooleanField(blank=True, default=False, null=True,
                help_text="Whether the complex has lighting for night play"),
        ),
        migrations.AlterField(
            model_name="courtcomplex", name="public_accessibility",
            field=models.IntegerField(blank=True, choices=[(1, "1 star"), (2, "2 stars"), (3, "3 stars"),
                (4, "4 stars"), (5, "5 stars")], default=3, null=True,
                help_text="Public accessibility rating (1-5 scale)"),
        ),
    ]
