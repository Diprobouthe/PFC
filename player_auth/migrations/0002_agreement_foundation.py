from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("player_auth", "0001_initial")]
    operations = [
        migrations.CreateModel(
            name="AgreementVersion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(max_length=16, choices=[("user", "User"), ("partner", "Partner")])),
                ("version", models.CharField(max_length=32)),
                ("language", models.CharField(max_length=10)),
                ("body", models.TextField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("kind", "version", "language"), name="unique_agreement_version_language")]},
        ),
        migrations.CreateModel(
            name="UserAgreementAcceptance",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("accepted_at", models.DateTimeField(auto_now_add=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="player_auth.pfcuser")),
                ("agreement", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="player_auth.agreementversion")),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("user", "agreement"), name="unique_user_agreement_acceptance")]},
        ),
    ]
