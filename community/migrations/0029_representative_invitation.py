import uuid
import django.db.models.deletion
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [("community", "0028_remote_discount_and_business_categories")]
    operations = [
        migrations.CreateModel(name="RepresentativeInvitation", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("access_version", models.PositiveBigIntegerField()),
            ("owner_version", models.PositiveBigIntegerField()),
            ("status", models.CharField(max_length=10, default="pending", choices=[
                ("pending", "Pending"), ("accepted", "Accepted"), ("declined", "Declined"),
                ("cancelled", "Cancelled"), ("expired", "Expired")])),
            ("expires_at", models.DateTimeField()),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("resolved_at", models.DateTimeField(null=True, blank=True)),
            ("sponsor", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                related_name="representative_invitations", to="community.sponsor")),
            ("player", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="teams.player")),
        ], options={"constraints": [models.UniqueConstraint(fields=["sponsor"],
            condition=Q(status="pending"), name="representative_one_pending")]}),
    ]
