from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("community", "0029_representative_invitation")]
    operations = [
        migrations.AddField(
            model_name="tournamententryplan", name="mode",
            field=models.CharField(max_length=12, default="fee",
                choices=[("fee", "Entry fee"), ("guarantee", "Participation Guarantee")]),
        ),
        migrations.AlterField(
            model_name="tournamententrypayment", name="status",
            field=models.CharField(max_length=12, default="held", choices=[
                ("held", "Reserved"), ("settled", "Paid to organizer"), ("refunded", "Refunded"),
                ("absent", "Confirmed absence — reserved"),
                ("forfeited", "Transferred to Community Treasury")]),
        ),
    ]
