from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0046_explorer_reward_policy")]
    operations = [
        migrations.CreateModel(name="PartnerIntroduction", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("confirmed_at", models.DateTimeField(auto_now_add=True)),
            ("sponsor", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="introduction", to="community.sponsor")),
            ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
        ]),
    ]
