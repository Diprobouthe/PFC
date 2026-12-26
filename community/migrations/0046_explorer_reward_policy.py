from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0045_explorer_decision")]
    operations = [
        migrations.AddField(model_name="rewardpolicy", name="explorer_discovery_units",
                            field=models.PositiveBigIntegerField(default=5000)),
        migrations.AddField(model_name="rewardpolicy", name="partner_introduction_units",
                            field=models.PositiveBigIntegerField(default=20000)),
    ]
