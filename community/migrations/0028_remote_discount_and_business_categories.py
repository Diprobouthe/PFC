import uuid
import django.db.models.deletion
from django.db import migrations, models
from django.db.models import Q


CATEGORIES = [("food", "Food & Drink"), ("accommodation", "Accommodation"),
    ("transport", "Transport"), ("sports", "Sports"), ("shopping", "Shopping"),
    ("health", "Health & Wellness"), ("entertainment", "Entertainment & Culture"),
    ("services", "Services")]


def seed_categories(apps, schema_editor):
    Category = apps.get_model("community", "BusinessCategory")
    for key, _ in CATEGORIES:
        Category.objects.get_or_create(key=key)


class Migration(migrations.Migration):
    dependencies = [("community", "0027_geo_indexes"), ("invites", "0007_message_type_and_read_status")]
    operations = [
        migrations.CreateModel(name="BusinessCategory", fields=[
            ("key", models.CharField(max_length=20, choices=CATEGORIES, primary_key=True, serialize=False)),
        ]),
        migrations.RunPython(seed_categories, migrations.RunPython.noop),
        migrations.AddField(model_name="sponsor", name="categories",
            field=models.ManyToManyField(blank=True, related_name="businesses", to="community.businesscategory")),
        migrations.AddField(model_name="sponsor", name="messaging_representative",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="represented_businesses", to="teams.player",
                help_text="Authorized PFC Messaging representative for coupon requests.")),
        migrations.AddField(model_name="marketoffer", name="reservation_required", field=models.BooleanField(default=False)),
        migrations.CreateModel(name="RemoteDiscountRequest", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("status", models.CharField(max_length=10, default="pending", choices=[
                ("pending", "Pending"), ("accepted", "Accepted"), ("declined", "Declined"),
                ("cancelled", "Cancelled"), ("expired", "Expired")])),
            ("terms", models.CharField(max_length=500)),
            ("final_price", models.DecimalField(max_digits=10, decimal_places=2)),
            ("expires_at", models.DateTimeField()),
            ("resolved_at", models.DateTimeField(null=True, blank=True)),
            ("privilege", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="remote_requests", to="community.discountpass")),
            ("sponsor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="community.sponsor")),
            ("offer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="community.marketoffer")),
            ("invitation", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="remote_discount", to="invites.invitation")),
            ("redemption", models.OneToOneField(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT, to="community.discountqr")),
        ], options={"constraints": [
            models.UniqueConstraint(fields=["privilege"], condition=Q(status="pending"), name="remote_discount_one_pending"),
            models.CheckConstraint(condition=(Q(status="accepted", redemption__isnull=False) |
                (~Q(status="accepted") & Q(redemption__isnull=True))), name="remote_discount_redemption_pair"),
        ]}),
    ]
