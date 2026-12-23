from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0037_evidence_business_review")]
    operations = [
        migrations.AddField(model_name="sponsoraccess", name="owner_reviews_seen_at",
                            field=models.DateTimeField(blank=True, null=True)),
    ]
