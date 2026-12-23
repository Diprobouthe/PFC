from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("billboard", "0017_billboardentry_location_verification"),
                    ("community", "0035_business_presence_enabled")]
    operations = [
        migrations.AddField(model_name="billboardentry", name="business",
            field=models.ForeignKey(to="community.sponsor", on_delete=django.db.models.deletion.PROTECT,
                                    null=True, blank=True, related_name="presence_entries")),
        migrations.AddField(model_name="billboardentry", name="business_checkin_id",
            field=models.UUIDField(null=True, blank=True, unique=True, editable=False)),
        migrations.AddField(model_name="billboardentry", name="business_checkin_access_version",
            field=models.PositiveBigIntegerField(null=True, blank=True, editable=False)),
        migrations.AlterField(model_name="billboardentry", name="court_complex",
            field=models.ForeignKey(to="courts.courtcomplex", on_delete=django.db.models.deletion.CASCADE,
                                    null=True, blank=True, help_text="Select court complex")),
        migrations.AlterField(model_name="billboardentry", name="action_type",
            field=models.CharField(max_length=20, choices=[
                ("AT_BUSINESS", "At a participating business"), ("AT_COURTS", "I'm at the courts"),
                ("GOING_TO_COURTS", "I'm going to the courts"),
                ("LOOKING_FOR_MATCH", "Looking to complete a PFC tournament match")])),
        migrations.AlterField(model_name="billboardentry", name="presence_source",
            field=models.CharField(max_length=20, default="manual", help_text="How this presence entry was created.",
                choices=[("partner_checkin", "Partner check-in"), ("manual", "Manual check-in"),
                         ("friendly_game", "Friendly game"), ("tournament_match", "Tournament match"),
                         ("post_game", "Post-game (30 min grace)")])),
        migrations.AlterField(model_name="billboardentry", name="location_verification",
            field=models.CharField(max_length=32, default="", blank=True, db_index=True,
                help_text="How the manual Court Complex proximity check was verified.",
                choices=[("partner_attested", "Partner-attested proximity"), ("normal_radius", "Normal radius pass"),
                         ("accuracy_assisted", "Accuracy-assisted pass"),
                         ("user_confirmed_ambiguous", "User-confirmed ambiguous venue")])),
        migrations.AddConstraint(model_name="billboardentry", constraint=models.CheckConstraint(condition=(
            models.Q(action_type='AT_BUSINESS', court_complex__isnull=True, business__isnull=False,
                     business_checkin_id__isnull=False, business_checkin_access_version__isnull=False,
                     presence_source='partner_checkin', location_verification='partner_attested') |
            (models.Q(court_complex__isnull=False, business__isnull=True, business_checkin_id__isnull=True,
                      business_checkin_access_version__isnull=True) & ~models.Q(action_type='AT_BUSINESS') &
             ~models.Q(presence_source='partner_checkin') & ~models.Q(location_verification='partner_attested'))
        ), name='billboard_presence_venue_type')),
    ]
