from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("invites", "0006_collective_purchase_build")]
    operations = [
        migrations.AlterField(model_name="invitation", name="invite_type",
            field=models.CharField(max_length=20, default="play",
                choices=[("message", "Message"), ("play", "Play Invite"), ("team_build", "Team Build Invite")])),
        migrations.AlterField(model_name="invitation", name="status",
            field=models.CharField(max_length=20, default="pending",
                choices=[("read", "Read"), ("pending", "Pending"), ("accepted", "Accepted"),
                         ("rejected", "Rejected"), ("expired", "Expired")])),
    ]
