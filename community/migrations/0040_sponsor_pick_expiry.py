from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [("community", "0039_evidence_review_rollout")]
    operations = [
        migrations.AddField(model_name="sponsor", name="pick_expires_at",
            field=models.DateTimeField(null=True, blank=True, help_text="PFC Pick expiry; keep inactive until collaboration is accepted.")),
        migrations.AddConstraint(model_name="sponsor", constraint=models.CheckConstraint(
            condition=Q(pick_expires_at__isnull=True) | Q(is_active=False, presence_enabled=False, corporate_discount_enabled=False, messaging_representative__isnull=True),
            name="community_pick_no_partner_features")),
    ]
