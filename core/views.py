import nh3
from django.conf import settings
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from accounts.roles import is_staff_member
from core.markdown import render_markdown
from core.models import Event, EventCategory, PortalSettings, Region, Season


def home(request):
    if request.user.is_authenticated:
        if is_staff_member(request.user):
            return redirect("staff:home")  # sends Viewers and up on to the admin portal
        return redirect("teams:dashboard")
    portal = PortalSettings.load()
    season = Season.current()
    events = []
    if portal.home_events_count:
        events = _public_events().filter(is_featured=True).upcoming()[: portal.home_events_count]
    return render(
        request,
        "home.html",
        {"season": season, "events": events, "intro": home_intro(portal.home_intro, season)},
    )


def privacy(request):
    portal = PortalSettings.load()
    contact = portal.privacy_contact_email or portal.staff_notification_email
    fields = {
        "organization": portal.organization_name,
        "contact": f"[{contact}](mailto:{contact})" if contact else "the competition organizers",
        "site": settings.SITE_NAME,
        "updated": portal.privacy_policy_updated.strftime("%B %-d, %Y"),
    }
    text = portal.privacy_policy
    for key, value in fields.items():
        if key != "contact":
            value = nh3.clean_text(value)
        text = text.replace("{{" + key + "}}", value)
    return render(request, "privacy.html", {"body": render_markdown(text)})


def home_intro(text, season):
    """The home page intro, with {{season}} filled in (escaped, like payment pages)."""
    if not text.strip():
        return ""
    text = text.replace("{{season}}", nh3.clean_text(season.name) if season else "")
    return render_markdown(text)


def _public_events():
    return (Event.objects.published().select_related("category", "competition__parent__calendar_event")
            .prefetch_related("regions"))


def _leads_to(region):
    """Ids of competitions above any competition held in `region`."""
    from competitions.models import Competition

    ids = set()
    for path in Competition.objects.filter(regions=region).values_list("tree_path", flat=True):
        ids.update(int(part) for part in path.split("/")[:-1])
    return ids


def event_list(request):
    portal = PortalSettings.load()
    show_past = request.GET.get("when") == "past"
    events = _public_events()
    events = events.past() if show_past else events.upcoming()

    region = Region.objects.filter(active=True, code=request.GET.get("region", "")).first()
    if region:
        # Events with no regions apply to everyone, and a region's view includes the competitions
        # its own competitions lead to (Western sees National CCDC, which WRCCDC Regionals is part of).
        events = events.filter(
            Q(regions=region) | Q(regions__isnull=True) | Q(competition__in=_leads_to(region))
        ).distinct()
    try:
        category_id = int(request.GET.get("category", ""))
    except ValueError:
        category_id = 0
    category = None
    if 0 < category_id <= 2**63 - 1:  # BigAutoField range
        category = EventCategory.objects.filter(pk=category_id).first()
    if category:
        events = events.filter(category=category)

    return render(
        request,
        "events/list.html",
        {
            "events": events,
            "title": portal.events_page_title,
            "intro": render_markdown(portal.events_intro) if portal.events_intro else "",
            "show_past": show_past,
            "regions": Region.objects.filter(active=True),
            "categories": EventCategory.objects.all(),
            "selected_region": region,
            "selected_category": category,
        },
    )


def event_detail(request, pk):
    event = get_object_or_404(_public_events(), pk=pk)
    competition = event.linked_competition
    part_of, includes = None, []
    if competition is not None:
        # Where it sits in the tree, as far as those competitions are on the calendar.
        parent = competition.parent
        if parent is not None and parent.calendar_event and parent.calendar_event.is_published:
            part_of = parent.calendar_event
        includes = list(_public_events().filter(competition__parent=competition).order_by("starts_at"))
    return render(
        request,
        "events/detail.html",
        {"event": event, "body": render_markdown(event.body) if event.body else "",
         "part_of": part_of, "includes": includes},
    )
