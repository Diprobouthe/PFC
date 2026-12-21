from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0030_participation_guarantee")]

    operations = [
        migrations.AddField(
            model_name="sponsor",
            name="timezone_name",
            field=models.CharField(blank=True, max_length=100,
                help_text="IANA business timezone, e.g. Europe/Athens. Blank uses the staff device's local time."),
        ),
    ]
