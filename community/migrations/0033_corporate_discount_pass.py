from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("community", "0032_sponsor_plan")]
    operations = [
        migrations.AddField(model_name="sponsor", name="corporate_discount_tier",
            field=models.CharField(choices=[("bronze", "Bronze"), ("silver", "Silver"), ("gold", "Gold")],
                                   default="bronze", max_length=6)),
        migrations.AddField(model_name="sponsor", name="corporate_discount_enabled",
            field=models.BooleanField(default=False)),
        migrations.AlterField(model_name="discountpass", name="player", field=models.ForeignKey(
            blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="discount_passes", to="teams.player")),
        migrations.AddField(model_name="discountpass", name="business", field=models.ForeignKey(
            blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="corporate_discount_passes", to="community.sponsor")),
        migrations.AddField(model_name="discountpass", name="business_period", field=models.DateField(blank=True, null=True)),
        migrations.RemoveConstraint(model_name="discountpass", name="discount_pass_positive"),
        migrations.AddConstraint(model_name="discountpass", constraint=models.CheckConstraint(
            condition=models.Q(duration_days__gt=0) & (
                models.Q(player__isnull=False, business__isnull=True, business_period__isnull=True, cost_units__gt=0) |
                models.Q(player__isnull=True, business__isnull=False, business_period__isnull=False, cost_units=0)),
            name="discount_pass_holder_and_cost")),
        migrations.AddConstraint(model_name="discountpass", constraint=models.UniqueConstraint(
            fields=["business", "business_period"], name="discount_pass_business_month")),
        migrations.AddField(model_name="discountqr", name="business_actor", field=models.ForeignKey(
            blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="corporate_discount_qrs", to="teams.player")),
    ]
