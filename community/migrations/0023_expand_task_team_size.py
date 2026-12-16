from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0022_simple_inventory")]
    operations = [
        migrations.RemoveConstraint(model_name="communitytask", name="community_task_team_size"),
        migrations.AddConstraint(model_name="communitytask", constraint=models.CheckConstraint(
            condition=models.Q(team_size__gte=2, team_size__lte=20), name="community_task_team_size")),
    ]
