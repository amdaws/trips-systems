import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Emails to the people planning a trip: a daily summary of its changes (Aaron, 7 Dec 2026; journeys/updates.py), each
    person's choice about them, and who made each change."""

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("journeys", "0039_day_custom_title"),
    ]

    operations = [
        migrations.AddField(
            model_name="trip",
            name="email_updates",
            field=models.BooleanField(
                default=False, verbose_name="email a daily summary of changes",
                help_text="Each morning, everyone planning this trip gets an email with what was added, changed and removed "
                          "since the last one. Nothing is sent on a day without changes. Each person can stop them for "
                          "themselves."),
        ),
        migrations.AddField(
            model_name="trip",
            name="updates_sent_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="tripchange",
            name="by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+",
                                    to=settings.AUTH_USER_MODEL),
        ),
        migrations.AlterField(
            model_name="tripchange",
            name="kind",
            field=models.CharField(choices=[("leg", "Transport"), ("stay", "Stay"), ("item", "Activity"), ("trip", "The trip itself")],
                                   max_length=4),
        ),
        migrations.CreateModel(
            name="TripEmailChoice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("updates", models.BooleanField(default=True, verbose_name="the daily summary of changes")),
                ("trip", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="email_choices", to="journeys.trip")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "constraints": [models.UniqueConstraint(fields=("trip", "user"), name="one_email_choice_per_trip")],
            },
        ),
    ]
