from django.db import migrations, models
class Migration(migrations.Migration):
    dependencies = [("teams", "0013_playerprofile_smart_preferences")]
    operations = [migrations.AddField(model_name="playerprofile", name="smart_learned", field=models.JSONField(default=dict, blank=True))]
