from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0010_sponsor_market_partner")]
    operations = [
        migrations.AddField(model_name="marketoffer", name="sponsor_credit_units",
            field=models.PositiveBigIntegerField(default=0)),
        migrations.AddField(model_name="marketorder", name="sponsor_credit_units",
            field=models.PositiveBigIntegerField(default=0)),
        migrations.AddConstraint(model_name="marketoffer",
            constraint=models.CheckConstraint(
                condition=models.Q(sponsor_credit_units=0) | models.Q(sponsor__isnull=False),
                name="community_offer_credit_requires_sponsor")),
        migrations.AddConstraint(model_name="marketorder",
            constraint=models.CheckConstraint(
                condition=models.Q(sponsor_credit_units=0) | models.Q(sponsor__isnull=False),
                name="community_order_credit_requires_sponsor")),
    ]
