import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0020_event_categories_as_competition_types")]

    operations = [
        migrations.AlterField(
            model_name="portalsettings",
            name="min_coaches",
            field=models.PositiveIntegerField(
                default=1, help_text="0 makes coaches optional.",
                validators=[django.core.validators.MaxValueValidator(500)],
            ),
        ),
        migrations.AlterField(
            model_name="portalsettings",
            name="max_coaches",
            field=models.PositiveIntegerField(default=2, validators=[django.core.validators.MaxValueValidator(500)]),
        ),
        migrations.AlterField(
            model_name="regionschedule",
            name="min_coaches",
            field=models.PositiveIntegerField(
                blank=True, null=True, help_text="0 makes coaches optional.",
                validators=[django.core.validators.MaxValueValidator(500)],
            ),
        ),
        migrations.AlterField(
            model_name="regionschedule",
            name="max_coaches",
            field=models.PositiveIntegerField(
                blank=True, null=True, validators=[django.core.validators.MaxValueValidator(500)],
            ),
        ),
    ]
