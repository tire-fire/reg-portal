"""A region schedule for every CCDC regional in the current season.

Deadlines start blank (registration follows the season's switch) and team
rules start blank (the CCDC defaults in Portal settings apply). Region leaders
fill in their own deadlines.
"""

from django.db import migrations

CODES = [
    "at-large", "mid-atlantic", "mid-west", "northeast", "pacific-rim",
    "rocky-mountain", "southeast", "southwest", "western",
]


def forwards(apps, schema_editor):
    Season = apps.get_model("core", "Season")
    Region = apps.get_model("core", "Region")
    RegionSchedule = apps.get_model("core", "RegionSchedule")
    season = Season.objects.filter(is_current=True).first()
    if season is None:
        return
    for region in Region.objects.filter(code__in=CODES):
        RegionSchedule.objects.get_or_create(season=season, region=region)


class Migration(migrations.Migration):
    dependencies = [("core", "0011_ccdc_2026_27_events")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
