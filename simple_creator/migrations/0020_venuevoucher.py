from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("simple_creator", "0019_scenariostage_third_place_playoff"),
    ]

    operations = [
        migrations.CreateModel(
            name="VenueVoucher",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=20, unique=True)),
                ("is_used", models.BooleanField(default=False)),
                ("used_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("court_complex", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="courts.courtcomplex")),
                ("used_for_tournament", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to="tournaments.tournament")),
            ],
        ),
    ]
