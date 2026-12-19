from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0026_sponsor_public_url")]
    operations = [
        migrations.AddIndex(model_name="sponsor",
            index=models.Index(fields=["latitude", "longitude"], name="community_sponsor_geo_idx")),
        migrations.AddIndex(model_name="sponsor",
            index=models.Index(fields=["longitude"], name="community_sponsor_lon_idx")),
    ]
