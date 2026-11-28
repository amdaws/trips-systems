from django.db import migrations, models


class Migration(migrations.Migration):
    """A trip's own address for booking emails (Trip.email_name; journeys/inbound.py)."""

    dependencies = [("journeys", "0033_co_organisers")]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="email_name",
            field=models.CharField(blank=True, max_length=40, null=True, unique=True, verbose_name="booking email address"),
        ),
    ]
