from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('teams', '0012_playerprofile_share_practice_statistics')]
    operations = [migrations.AddField(model_name='playerprofile', name='smart_preferences', field=models.JSONField(default=dict, blank=True))]
