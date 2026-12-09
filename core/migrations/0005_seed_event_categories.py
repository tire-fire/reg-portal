from django.db import migrations

CATEGORIES = [
    ("Regional", "#2563eb"),
    ("Nationals", "#7c2d12"),
    ("Deadline", "#b45309"),
    ("Info session", "#16a34a"),
    ("Other", "#6b7280"),
]


def seed(apps, schema_editor):
    EventCategory = apps.get_model("core", "EventCategory")
    for order, (name, color) in enumerate(CATEGORIES):
        EventCategory.objects.get_or_create(name=name, defaults={"color": color, "order": order})


class Migration(migrations.Migration):
    dependencies = [("core", "0004_events")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
