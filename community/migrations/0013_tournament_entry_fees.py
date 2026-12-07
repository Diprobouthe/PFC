from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("community", "0012_tournament_prize_plan"),
        ("tournaments", "0038_melee_frozen_podium"),
    ]

    operations = [
        migrations.CreateModel(
            name="TournamentEntryPlan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("fee_units", models.PositiveBigIntegerField()),
                ("status", models.CharField(choices=[("open", "Collecting"), ("settled", "Completed"), ("cancelled", "Cancelled")], default="open", max_length=12)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("settled_units", models.PositiveBigIntegerField(default=0)),
                ("tournament", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="community_entry_plan", to="tournaments.tournament")),
                ("organizer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
                ("beneficiary", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="community.wallet")),
            ],
            options={"constraints": [models.CheckConstraint(condition=models.Q(("fee_units__gt", 0)), name="community_entry_fee_positive")]},
        ),
        migrations.CreateModel(
            name="TournamentEntryPayment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("units", models.PositiveBigIntegerField()),
                ("status", models.CharField(choices=[("held", "Reserved"), ("settled", "Paid to organizer"), ("refunded", "Refunded")], default="held", max_length=12)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("plan", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="payments", to="community.tournamententryplan")),
                ("registration", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="community_entry_payment", to="tournaments.meleeplayer")),
                ("player", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(("units__gt", 0)), name="community_entry_payment_positive"),
                models.UniqueConstraint(condition=models.Q(("status", "held")), fields=("plan", "player"), name="community_one_held_entry_per_player"),
            ]},
        ),
    ]
