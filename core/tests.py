from datetime import datetime, timedelta, timezone as dt_timezone

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Event, EventCategory, PortalSettings, Region
from core.templatetags.events import event_when


def make_event(title, days, *, length_days=None, **extra):
    start = timezone.now() + timedelta(days=days)
    end = start + timedelta(days=length_days) if length_days is not None else None
    defaults = {"is_published": True}
    defaults.update(extra)
    return Event.objects.create(title=title, starts_at=start, ends_at=end, **defaults)


class EventListTests(TestCase):
    def test_upcoming_hides_past_drafts_and_finished(self):
        make_event("Western Regional", 10)
        make_event("Last year", -30)
        make_event("Draft", 5, is_published=False)
        make_event("Running now", -1, length_days=2)

        response = self.client.get(reverse("event_list"))
        self.assertContains(response, "Western Regional")
        self.assertContains(response, "Running now")
        self.assertContains(response, "Happening now")
        self.assertNotContains(response, "Last year")
        self.assertNotContains(response, "Draft")

        past = self.client.get(reverse("event_list") + "?when=past")
        self.assertContains(past, "Last year")
        self.assertNotContains(past, "Western Regional")

    def test_upcoming_sorted_by_start(self):
        make_event("Later", 20)
        make_event("Sooner", 2)
        titles = [e.title for e in Event.objects.published().upcoming()]
        self.assertEqual(titles, ["Sooner", "Later"])

    def test_region_filter_includes_all_region_events(self):
        west, east = Region.objects.get(code="western"), Region.objects.get(code="eastern")
        make_event("West only", 3).regions.add(west)
        make_event("East only", 3).regions.add(east)
        make_event("Everyone", 3)

        response = self.client.get(reverse("event_list") + "?region=western")
        self.assertContains(response, "West only")
        self.assertContains(response, "Everyone")
        self.assertNotContains(response, "East only")

    def test_category_filter(self):
        deadline = EventCategory.objects.get(name="Deadline")
        make_event("Registration closes", 3, category=deadline)
        make_event("Info night", 3, category=EventCategory.objects.get(name="Info session"))
        response = self.client.get(reverse("event_list") + f"?category={deadline.pk}")
        self.assertContains(response, "Registration closes")
        self.assertNotContains(response, "Info night")

    def test_configurable_title_and_intro_are_sanitized(self):
        portal = PortalSettings.load()
        portal.events_page_title = "Season calendar"
        portal.events_intro = "**Mark your calendars.** <script>alert(1)</script>"
        portal.save()
        response = self.client.get(reverse("event_list"))
        self.assertContains(response, "Season calendar")
        self.assertContains(response, "<strong>Mark your calendars.</strong>")
        self.assertNotContains(response, "<script>")


class EventDetailTests(TestCase):
    def test_published_detail_renders_markdown_and_link(self):
        event = make_event(
            "Nationals", 40, body="## Schedule\n\n- Day 1", link_url="https://example.test/rsvp",
            link_label="RSVP",
        )
        response = self.client.get(reverse("event_detail", args=[event.pk]))
        self.assertContains(response, "<h2>Schedule</h2>", html=True)
        self.assertContains(response, "RSVP")

    def test_unpublished_is_404(self):
        event = make_event("Secret", 4, is_published=False)
        self.assertEqual(self.client.get(reverse("event_detail", args=[event.pk])).status_code, 404)

    def test_end_before_start_is_invalid(self):
        event = Event(title="Bad", starts_at=timezone.now(), ends_at=timezone.now() - timedelta(hours=1))
        with self.assertRaises(ValidationError):
            event.clean()


class HomePageEventTests(TestCase):
    def test_home_shows_featured_upcoming_up_to_limit(self):
        for i in range(4):
            make_event(f"Featured {i}", i + 1, is_featured=True)
        make_event("Not featured", 1)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Featured 0")
        self.assertContains(response, "Featured 2")
        self.assertNotContains(response, "Featured 3")
        self.assertNotContains(response, "Not featured")

    def test_zero_hides_section(self):
        make_event("Featured", 1, is_featured=True)
        portal = PortalSettings.load()
        portal.home_events_count = 0
        portal.save()
        self.assertNotContains(self.client.get(reverse("home")), "Upcoming events")


class EventWhenTests(TestCase):
    def at(self, *args):
        return datetime(*args, tzinfo=dt_timezone.utc)

    def test_formats(self):
        same_day = Event(starts_at=self.at(2027, 3, 14, 9), ends_at=self.at(2027, 3, 14, 17))
        self.assertEqual(event_when(same_day), "Sun, Mar 14, 2027 · 9:00 AM – 5:00 PM UTC")
        all_day = Event(all_day=True, starts_at=self.at(2027, 3, 14), ends_at=self.at(2027, 3, 16))
        self.assertEqual(event_when(all_day), "Mar 14 – 16, 2027")
        deadline = Event(all_day=True, starts_at=self.at(2027, 1, 31))
        self.assertEqual(event_when(deadline), "Sun, Jan 31, 2027")
