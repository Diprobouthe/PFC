from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("community", "0040_sponsor_pick_expiry")]
    operations = [migrations.AddField(model_name="sponsor", name="experience_profile",
                                      field=models.JSONField(default=dict, blank=True))]
