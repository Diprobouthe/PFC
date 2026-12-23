from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billboard", "0018_business_presence")]
    operations = [
        migrations.AlterField(model_name="billboardentry", name="action_type",
            field=models.CharField(max_length=20, choices=[
                ("AT_BUSINESS", "At a participating business"),
                ("GOING_TO_BUSINESS", "Going to a participating business"),
                ("AT_COURTS", "I'm at the courts"), ("GOING_TO_COURTS", "I'm going to the courts"),
                ("LOOKING_FOR_MATCH", "Looking to complete a PFC tournament match")])),
        migrations.RemoveConstraint(model_name="billboardentry", name="billboard_presence_venue_type"),
        migrations.AddConstraint(model_name="billboardentry", constraint=models.CheckConstraint(condition=(models.Q(action_type='AT_BUSINESS', court_complex__isnull=True, business__isnull=False,
                         business_checkin_id__isnull=False, business_checkin_access_version__isnull=False,
                         presence_source='partner_checkin', location_verification='partner_attested') |
                models.Q(action_type='GOING_TO_BUSINESS', court_complex__isnull=True, business__isnull=False,
                         business_checkin_id__isnull=True, business_checkin_access_version__isnull=True,
                         presence_source='manual', location_verification='', arrival_at__isnull=False) |
                (models.Q(court_complex__isnull=False, business__isnull=True, business_checkin_id__isnull=True,
                          business_checkin_access_version__isnull=True) & ~models.Q(action_type__in=['AT_BUSINESS', 'GOING_TO_BUSINESS']) &
                 ~models.Q(presence_source='partner_checkin') & ~models.Q(location_verification='partner_attested'))
            ), name='billboard_presence_venue_type')),
        migrations.AddConstraint(model_name="billboardentry", constraint=models.UniqueConstraint(
            fields=["codename", "business"],
            condition=models.Q(action_type="GOING_TO_BUSINESS", is_active=True, going_status="active"),
            name="unique_active_going_per_player_business")),
    ]
