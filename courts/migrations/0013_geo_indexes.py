from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("courts", "0012_courtcomplex_discoverable")]
    operations = [
        migrations.AddIndex(model_name="courtcomplex",
            index=models.Index(fields=["latitude", "longitude"], name="courts_complex_geo_idx")),
        migrations.AddIndex(model_name="courtcomplex",
            index=models.Index(fields=["longitude"], name="courts_complex_lon_idx")),
    ]
