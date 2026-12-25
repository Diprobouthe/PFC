from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [("player_auth", "0003_seed_agreements"), ("community", "0042_smart_prediction")]
    operations = [
        migrations.CreateModel(
            name="PartnerApplication",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("business_name", models.CharField(max_length=200)),
                ("representative_name", models.CharField(max_length=150)),
                ("contact_email", models.EmailField(max_length=254)),
                ("accepted_at", models.DateTimeField(auto_now_add=True)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("approved", "Approved"), ("declined", "Declined")], default="pending", max_length=12)),
                ("applicant", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="player_auth.pfcuser")),
                ("agreement", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="player_auth.agreementversion")),
                ("sponsor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="community.sponsor")),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("applicant", "agreement", "business_name"), name="unique_partner_application_version")]},
        ),
        migrations.CreateModel(
            name="PartnerAgreementAcceptance",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("representative_name", models.CharField(max_length=150)),
                ("contact_email", models.EmailField(max_length=254)),
                ("owner_version", models.PositiveBigIntegerField()),
                ("accepted_at", models.DateTimeField(auto_now_add=True)),
                ("sponsor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="community.sponsor")),
                ("agreement", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="player_auth.agreementversion")),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("sponsor", "agreement"), name="unique_partner_agreement_acceptance")]},
        ),
    ]
