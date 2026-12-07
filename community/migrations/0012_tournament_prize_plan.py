from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("community", "0011_sponsor_delivery_credit"),
        ("tournaments", "0038_melee_frozen_podium"),
    ]

    operations = [
        migrations.CreateModel(
            name="TournamentPrizePlan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("pool_units", models.PositiveBigIntegerField(default=0)),
                ("sponsor_units", models.PositiveBigIntegerField(default=0)),
                ("sponsor_credit_units", models.PositiveBigIntegerField(default=0)),
                ("title_snapshot", models.CharField(blank=True, max_length=100)),
                ("description_snapshot", models.TextField(blank=True)),
                ("sponsor_name_snapshot", models.CharField(blank=True, max_length=200)),
                ("offer_revision", models.DateTimeField(blank=True, null=True)),
                ("policy_version", models.PositiveSmallIntegerField(default=1)),
                ("status", models.CharField(choices=[("reserved", "Funded"), ("settled", "Awarded"), ("cancelled", "Cancelled")], default="reserved", max_length=12)),
                ("result", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("tournament", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="community_prize_plan", to="tournaments.tournament")),
                ("organizer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
                ("payer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="community.wallet")),
                ("offer", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="community.marketoffer")),
                ("sponsor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="community.sponsor")),
            ],
        ),
        migrations.AddField(
            model_name="marketorder",
            name="prize_plan",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="collection_order", to="community.tournamentprizeplan"),
        ),
    ]
