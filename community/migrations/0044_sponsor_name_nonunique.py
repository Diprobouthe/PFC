from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0043_place_discovery")]
    operations = [migrations.AlterField(model_name="sponsor", name="name", field=models.CharField(max_length=200))]
