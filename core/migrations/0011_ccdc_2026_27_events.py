"""The 2026-2027 CCDC calendar: invitationals, qualifiers, regionals and Nationals.

Dates are all-day events. They're stored at 12:00 UTC (start) and 23:59 UTC
(end) so the calendar day is right in every US time zone. Edit or add events
in Admin → Events → Events.
"""

import datetime

from django.db import migrations

UTC = datetime.timezone.utc

NEW_CATEGORIES = [("Invitational", "#0891b2", 1), ("Qualifier", "#7c3aed", 2)]

TENTATIVE = "Tentative date; it may change."

# (title, category, first day, last day or None, region codes ([] = all), location, summary, body, featured)
EVENTS = [
    # Western (WRCCDC)
    *[
        (f"WRCCDC Invitational {n}", "Invitational", day, None, ["western"], "", TENTATIVE, "", False)
        for n, day in enumerate(
            ["2026-10-03", "2026-10-31", "2026-11-21", "2027-01-09", "2027-02-06"], start=1
        )
    ],
    ("WRCCDC Qualifiers", "Qualifier", "2027-03-06", None, ["western"], "", "", "", False),
    ("WRCCDC Regionals", "Regional", "2027-04-16", "2027-04-18", ["western"], "", "", "", True),
    # Pacific Rim (PRCCDC)
    ("PRCCDC Regionals", "Regional", "2027-03-26", "2027-03-28", ["pacific-rim"], "In person",
     "The Pacific Rim in-person competition.", "", True),
    # Mid-Atlantic, Mid-West and Rocky Mountain share invitationals.
    *[
        (f"MA/MW/RM Invitational {n}", "Invitational", day, None,
         ["mid-atlantic", "mid-west", "rocky-mountain"], "",
         f"Shared by Mid-Atlantic, Mid-West and Rocky Mountain. {TENTATIVE}", "", False)
        for n, day in enumerate(
            ["2026-10-03", "2026-10-10", "2026-10-17", "2026-10-24", "2026-11-07", "2026-11-14"], start=1
        )
    ],
    ("MACCDC Qualifier", "Qualifier", "2027-01-16", None, ["mid-atlantic"], "", TENTATIVE, "", False),
    ("RMCCDC Qualifier", "Qualifier", "2027-01-23", None, ["rocky-mountain"], "", TENTATIVE, "", False),
    ("MWCCDC Qualifier: Minnesota & Indiana", "Qualifier", "2027-01-30", None, ["mid-west"], "",
     f"For teams from Minnesota and Indiana. {TENTATIVE}", "", False),
    ("MWCCDC Qualifier: Ohio, Michigan, Kentucky, Iowa & Wisconsin", "Qualifier", "2027-02-06", None,
     ["mid-west"], "", f"For teams from Ohio, Michigan, Kentucky, Iowa and Wisconsin. {TENTATIVE}", "", False),
    ("MWCCDC Qualifier: Illinois & Missouri", "Qualifier", "2027-02-13", None, ["mid-west"], "",
     f"For teams from Illinois and Missouri. {TENTATIVE}", "", False),
    ("MWCCDC Wildcard", "Qualifier", "2027-02-20", None, ["mid-west"], "", TENTATIVE, "", False),
    ("RMCCDC Regionals", "Regional", "2027-03-05", "2027-03-06", ["rocky-mountain"], "", TENTATIVE, "", True),
    ("MWCCDC Regionals", "Regional", "2027-03-19", "2027-03-20", ["mid-west"], "", TENTATIVE, "", True),
    ("MACCDC Regionals", "Regional", "2027-03-26", "2027-03-27", ["mid-atlantic"], "", TENTATIVE, "", True),
    # Nationals
    ("National CCDC", "Nationals", "2027-05-07", "2027-05-08", [],
     "Lucas Oil Stadium, Indianapolis, IN",
     "In person at Lucas Oil Stadium in Indianapolis. Travel days are May 6 and May 9.",
     "The National Collegiate Cyber Defense Competition is **in person** on **May 7 and 8, 2027** "
     "at Lucas Oil Stadium in Indianapolis, Indiana.\n\n"
     "Teams should plan to travel on **May 6** and return on **May 9**.",
     True),
]


def _start(day):
    return datetime.datetime.fromisoformat(day).replace(hour=12, tzinfo=UTC)


def _end(day):
    return datetime.datetime.fromisoformat(day).replace(hour=23, minute=59, tzinfo=UTC)


def forwards(apps, schema_editor):
    Event = apps.get_model("core", "Event")
    EventCategory = apps.get_model("core", "EventCategory")
    Region = apps.get_model("core", "Region")

    for name, color, order in NEW_CATEGORIES:
        EventCategory.objects.get_or_create(name=name, defaults={"color": color, "order": order})
    categories = {c.name: c for c in EventCategory.objects.all()}
    regions = {r.code: r for r in Region.objects.all()}

    for title, category, first, last, codes, location, summary, body, featured in EVENTS:
        event, created = Event.objects.get_or_create(
            title=title,
            starts_at=_start(first),
            defaults={
                "category": categories.get(category),
                "ends_at": _end(last or first),
                "all_day": True,
                "location": location,
                "summary": summary,
                "body": body,
                "is_published": True,
                "is_featured": featured,
            },
        )
        if created:
            event.regions.set([regions[c] for c in codes if c in regions])


def backwards(apps, schema_editor):
    Event = apps.get_model("core", "Event")
    for title, _, first, *_ in EVENTS:
        Event.objects.filter(title=title, starts_at=_start(first)).delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0010_ccdc_portal_defaults")]

    operations = [migrations.RunPython(forwards, backwards)]
