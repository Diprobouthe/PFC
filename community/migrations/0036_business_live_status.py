from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0035_business_presence_enabled")]
    operations = [
        migrations.CreateModel(
            name="BusinessLiveStatus",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("activity", models.CharField(blank=True, choices=[("calm", "Calm"), ("lively", "Lively"), ("very_lively", "Very lively"), ("full", "Full")], default="", max_length=12)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sponsor", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="live_status", to="community.sponsor")),
            ],
        ),
    ]
