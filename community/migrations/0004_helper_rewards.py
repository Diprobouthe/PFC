from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0003_tasks_and_crowd_reports")]
    operations = [
        migrations.AddField(model_name="rewardpolicy", name="third_party_score_units",
                            field=models.PositiveBigIntegerField(default=500)),
        migrations.AddField(model_name="rewardpolicy", name="super_melee_units",
                            field=models.PositiveBigIntegerField(default=3000)),
        migrations.AddField(model_name="rewardpolicy", name="delegated_training_units",
                            field=models.PositiveBigIntegerField(default=500)),
        migrations.CreateModel(name="HelperEvent", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("kind", models.CharField(max_length=24)),
            ("source_id", models.CharField(max_length=100)),
            ("evidence_id", models.CharField(max_length=100)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
        ], options={
            "constraints": [models.UniqueConstraint(fields=("kind", "player", "source_id", "evidence_id"),
                                                     name="community_unique_helper_event")],
            "indexes": [models.Index(fields=["kind", "source_id"], name="community_helper_source_idx")],
        }),
    ]
