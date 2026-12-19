import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("community", "0025_business_profiles_and_ratings"),
    ]

    operations = [
        migrations.AddField(
            model_name="sponsor",
            name="public_url",
            field=models.URLField(
                blank=True, max_length=500,
                validators=[django.core.validators.URLValidator(schemes=["http", "https"])],
            ),
        ),
    ]
