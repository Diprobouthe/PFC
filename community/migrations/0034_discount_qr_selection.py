from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0033_corporate_discount_pass")]
    operations = [
        migrations.AddField(model_name="discountqr", name="selected_offer",
            field=models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="selected_discount_qrs", to="community.marketoffer")),
        migrations.AddField(model_name="discountqr", name="selected_price",
            field=models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)),
        migrations.AddField(model_name="discountqr", name="selected_sponsor",
            field=models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="selected_discount_qrs", to="community.sponsor")),
    ]
