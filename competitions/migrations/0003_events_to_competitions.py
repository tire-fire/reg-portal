"""Turn the calendar's competition events into competitions, nested as a tree.

Every event in a competition-type category (Invitational, Qualifier, Wildcard, Regional,
Nationals, Practice) that isn't already a competition's calendar entry becomes a draft
competition in the current season, with the event as its calendar entry. A season ends with
Nationals, so events from before the last Nationals that has already happened belong to an
earlier season and are left as they are.


- Nationals events are the top of the tree.
- Regionals are part of the season's National CCDC.
- Everything else is part of its region's Regionals; one spanning several regions (e.g. the
  shared MA/MW/RM invitationals) is part of National CCDC instead.

Nothing is entered yet and no upload slots are added: organizers do that per competition.
"""

from django.db import migrations
from django.utils import timezone

ORDER = {"Nationals": 0, "Regional": 1}


def forwards(apps, schema_editor):
    Competition = apps.get_model("competitions", "Competition")
    Event = apps.get_model("core", "Event")
    EventCategory = apps.get_model("core", "EventCategory")
    Region = apps.get_model("core", "Region")
    Season = apps.get_model("core", "Season")

    season = Season.objects.filter(is_current=True).first()
    if season is None:
        return
    wildcard = EventCategory.objects.filter(name="Wildcard", is_competition_type=True).first()
    nationals_region = Region.objects.filter(code="nationals").first()
    events = (Event.objects.filter(category__is_competition_type=True, competition__isnull=True)
              .select_related("category").prefetch_related("regions"))
    now = timezone.now()
    past_nationals = [e.ends_at or e.starts_at for e in events
                      if e.category.name == "Nationals" and (e.ends_at or e.starts_at) < now]
    if past_nationals:
        last_season_ended = max(past_nationals)
        events = [e for e in events if e.starts_at > last_season_ended]
    events = sorted(events, key=lambda e: (ORDER.get(e.category.name, 2), e.starts_at))

    def path(competition):
        own = f"{competition.pk:06d}"
        return f"{competition.parent.tree_path}/{own}" if competition.parent_id else own

    national = None
    regionals = {}  # region id -> Regionals competition
    for event in events:
        category = event.category
        if wildcard and "wildcard" in event.title.lower() and category.pk != wildcard.pk:
            category = wildcard
            event.category = wildcard
            event.save(update_fields=["category"])
        regions = list(event.regions.all())
        if category.name == "Nationals" and not regions and nationals_region:
            regions = [nationals_region]
        parent = None
        if category.name == "Regional":
            parent = national
        elif category.name != "Nationals":
            homes = {regionals.get(r.pk) for r in regions}
            parent = homes.pop() if len(homes) == 1 and None not in homes else national
        competition = Competition.objects.create(
            name=event.title, season=season, category=category, parent=parent, status="draft",
            starts_at=event.starts_at, ends_at=event.ends_at, calendar_event=event,
        )
        competition.tree_path = path(competition)
        competition.save(update_fields=["tree_path"])
        competition.regions.set(regions)
        if regions and set(event.regions.values_list("pk", flat=True)) != {r.pk for r in regions}:
            event.regions.set(regions)
        if category.name == "Nationals" and national is None:
            national = competition
        if category.name == "Regional":
            for region in regions:
                regionals.setdefault(region.pk, competition)


class Migration(migrations.Migration):
    dependencies = [
        ("competitions", "0002_competition_tree"),
        ("core", "0020_event_categories_as_competition_types"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
