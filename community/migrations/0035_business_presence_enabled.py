from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0034_discount_qr_selection")]
    operations = [
        migrations.AddField(model_name="sponsor", name="presence_enabled",
            field=models.BooleanField(default=False, help_text="Enable pilot business Presence check-ins.")),
    ]
