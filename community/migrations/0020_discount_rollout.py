from django.db import migrations, models
import django.db.models.deletion


def initialize(apps, schema_editor):
    apps.get_model("community", "DiscountRollout").objects.using(
        schema_editor.connection.alias).get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [("community", "0019_discount_qr")]
    operations = [
        migrations.CreateModel(
            name="DiscountRollout",
            fields=[
                ("id", models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False, serialize=False)),
                ("mode", models.CharField(max_length=8, choices=[("disabled", "Disabled"), ("testing", "Testing"), ("live", "Live")], default="disabled")),
                ("player_ids", models.JSONField(default=list, blank=True)),
                ("sponsor_ids", models.JSONField(default=list, blank=True)),
                ("revision", models.PositiveIntegerField(default=0)),
                ("changed_at", models.DateTimeField(auto_now=True)),
                ("changed_by", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(id=1), name="discount_rollout_singleton"),
                models.CheckConstraint(condition=models.Q(mode__in=["disabled", "testing", "live"]), name="discount_rollout_valid_mode"),
            ]},
        ),
        migrations.CreateModel(
            name="DiscountRolloutEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("revision", models.PositiveIntegerField(unique=True)),
                ("mode", models.CharField(max_length=8, choices=[("disabled", "Disabled"), ("testing", "Testing"), ("live", "Live")])),
                ("player_ids", models.JSONField(default=list, blank=True)),
                ("sponsor_ids", models.JSONField(default=list, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
            ],
            options={"ordering": ["-revision"]},
        ),
        migrations.RunPython(initialize, migrations.RunPython.noop),
    ]
