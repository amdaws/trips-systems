from django.db import migrations, models


class Migration(migrations.Migration):
    """A train can be ticked as high-speed when its number isn't known (Aaron, 5 Dec 2026: every high-speed train in red)."""

    dependencies = [("journeys", "0037_bookingimport_edits")]

    operations = [
        migrations.AddField(
            model_name="leg",
            name="high_speed",
            field=models.BooleanField(
                default=False, verbose_name="high-speed train",
                help_text="Tick it for a high-speed train whose number you don't know (a G, D or C train number counts by itself): "
                          "high-speed trains show in red.",
            ),
        ),
    ]
