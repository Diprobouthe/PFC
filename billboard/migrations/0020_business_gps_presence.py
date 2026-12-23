from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billboard", "0019_business_arrival")]
    operations = [
        migrations.RemoveConstraint(model_name="billboardentry", name="billboard_presence_venue_type"),
        migrations.AddConstraint(model_name="billboardentry", constraint=models.CheckConstraint(condition=(
                models.Q(action_type='AT_BUSINESS', court_complex__isnull=True, business__isnull=False,
                         business_checkin_id__isnull=False, business_checkin_access_version__isnull=False,
                         presence_source='partner_checkin', location_verification='partner_attested') |
                models.Q(action_type='AT_BUSINESS', court_complex__isnull=True, business__isnull=False,
                         business_checkin_id__isnull=True, business_checkin_access_version__isnull=True,
                         presence_source='manual', location_verification__in=[
                             'normal_radius', 'accuracy_assisted', 'user_confirmed_ambiguous']) |
                models.Q(action_type='GOING_TO_BUSINESS', court_complex__isnull=True, business__isnull=False,
                         business_checkin_id__isnull=True, business_checkin_access_version__isnull=True,
                         presence_source='manual', location_verification='', arrival_at__isnull=False) |
                (models.Q(court_complex__isnull=False, business__isnull=True, business_checkin_id__isnull=True,
                          business_checkin_access_version__isnull=True) & ~models.Q(action_type__in=['AT_BUSINESS', 'GOING_TO_BUSINESS']) &
                 ~models.Q(presence_source='partner_checkin') & ~models.Q(location_verification='partner_attested'))
            ), name='billboard_presence_venue_type')),
    ]
