from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("invites", "0005_task_build_type")]
    operations = [
        migrations.AlterField(model_name="teambuildsession", name="build_type",
            field=models.CharField(max_length=20, default="normal",
                choices=[("normal", "Normal Team"), ("tournament", "Tournament Team (temporary)"),
                         ("task", "Community Task Team"), ("collective_purchase", "Collective Purchase Team")])),
    ]
