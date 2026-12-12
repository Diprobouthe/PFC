from django.db import migrations, models
import django.db.models.deletion
import community.models
import uuid


class Migration(migrations.Migration):
    dependencies = [("community", "0021_discount_internal_provider")]
    operations = [
        migrations.CreateModel(name="InventoryItem", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("name", models.CharField(max_length=100)),
            ("variant", models.CharField(max_length=100, blank=True)),
            ("quantity", models.PositiveIntegerField(default=0)),
            ("image", models.ImageField(upload_to=community.models.inventory_image_path, blank=True)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("sponsor", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_items", to="community.sponsor")),
        ], options={"ordering": ["name", "variant", "pk"]}),
        migrations.CreateModel(name="InventoryMovement", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("delta", models.IntegerField()),
            ("balance", models.PositiveIntegerField()),
            ("reason", models.CharField(max_length=32)),
            ("reference", models.CharField(max_length=100, blank=True)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("item", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                related_name="movements", to="community.inventoryitem")),
            ("actor", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT, to="teams.player")),
            ("sponsor_access", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT, to="community.sponsoraccess")),
        ], options={"ordering": ["-created_at", "-pk"]}),
        migrations.AddField(model_name="marketoffer", name="inventory_item",
            field=models.OneToOneField(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="market_offer", to="community.inventoryitem")),
    ]
