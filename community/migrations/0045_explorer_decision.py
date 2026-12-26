from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0044_sponsor_name_nonunique")]
    operations = [
        migrations.CreateModel(name="ExplorerDecision", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("approved", models.BooleanField()),
            ("decided_at", models.DateTimeField(auto_now_add=True)),
            ("discovery", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="editorial_decisions", to="community.placediscovery")),
            ("sponsor", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="explorer_decision", to="community.sponsor")),
        ]),
    ]
