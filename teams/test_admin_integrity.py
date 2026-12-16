from unittest.mock import patch

from django.contrib import admin
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import RoleMapping
from core.models import Region, RegionSchedule, Season, TeamState

from . import services
from .models import Team
from .tests import registration, staff_user


class AdminIntegrityTests(TestCase):
    def setUp(self):
        self.team = services.register_team(Season.current(), registration(), send_invites=False)
        self.changelist = reverse("admin:teams_team_changelist")
        self.change = reverse("admin:teams_team_change", args=[self.team.pk])
        self.client.force_login(staff_user("organizer@example.org", "circus-organizers"))

    def roster_rows(self):
        return [dict(id=m.pk, full_name=m.full_name, email=m.email) for m in self.team.members.all()]

    def post_roster(self, rows):
        return self.client.post(self.change, {
            "school_name": self.team.school_name, "region": self.team.region_id,
            "payment_status": self.team.payment_status, "members-TOTAL_FORMS": len(rows),
            "members-INITIAL_FORMS": sum("id" in row for row in rows),
            **{f"members-{i}-{key}": value for i, row in enumerate(rows) for key, value in row.items()},
        })

    def test_roster_post_preserves_login_emails_and_fresh_state(self):
        second = services.add_coach(self.team, full_name="Other Coach", email="other@example.org")
        rows = self.roster_rows()
        original = {row["id"]: row["email"] for row in rows}
        for row in rows:
            row.update(email="forged@example.org", full_name="Updated name")
        registered = TeamState.objects.get(slug="registered")
        lock_seasons = services.lock_seasons

        def complete_transition(season_ids):
            lock_seasons(season_ids)
            Team.objects.filter(pk=self.team.pk).update(state=registered)

        with patch.object(services, "lock_seasons", side_effect=complete_transition):
            response = self.post_roster(rows)
        self.assertRedirects(response, self.changelist)
        self.team.refresh_from_db()
        self.assertEqual(self.team.state, registered)
        self.assertEqual(dict(self.team.members.values_list("id", "email")), original)
        second.refresh_from_db()
        self.assertEqual(second.full_name, "Updated name")

    def test_roster_counts_omitted_competitor_but_allows_an_alternate(self):
        RegionSchedule.objects.update_or_create(
            season=self.team.season, region=self.team.region, defaults={"max_members": 2, "max_alternates": 1}
        )
        rows = self.roster_rows()
        services.add_member(self.team, full_name="Joined", email="joined@example.org")
        new = dict(full_name="New", email="new@example.org")
        self.assertContains(self.post_roster(rows + [new]), "at most 2 competitors")
        self.assertRedirects(self.post_roster(rows + [dict(new, is_alternate="on")]), self.changelist)
        self.assertTrue(self.team.members.get(email=new["email"]).is_alternate)

    def test_deleted_row_cannot_be_silently_ignored(self):
        member = services.add_member(self.team, full_name="Member", email="member@example.org")
        rows = self.roster_rows()
        next(row for row in rows if row["id"] == member.pk)["DELETE"] = "on"
        member.delete()
        self.assertContains(self.post_roster(rows), "The roster changed. Reload the team")

    def test_delete_requires_administrator_in_each_region(self):
        mapping = RoleMapping.objects.create(group_name="west-admin", role="administrator")
        mapping.regions.add(self.team.region)
        self.client.force_login(staff_user("west@example.org", "west-admin", "circus-viewers"))
        self.team.events.all().delete()  # Audit permissions must not mask the region check.
        east = Team.objects.create(
            team_id="east", season=self.team.season, state=self.team.state,
            region=Region.objects.get(code="eastern"), school_name="East",
        )
        delete = reverse("admin:teams_team_delete", args=[east.pk])
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)
        selection = {"action": "delete_selected", "post": "yes", "_selected_action": [self.team.pk, east.pk]}
        self.assertEqual(self.client.post(self.changelist, selection).status_code, 403)
        self.assertTrue(Team.objects.filter(pk=self.team.pk).exists())
        selection["_selected_action"] = [self.team.pk]
        self.assertRedirects(self.client.post(self.changelist, selection), self.changelist)
        self.assertEqual(set(Team.objects.values_list("pk", flat=True)), {east.pk})

    def test_bulk_delete_keeps_the_selection_frozen_after_waiting_for_lock(self):
        newcomer = Team.objects.create(
            team_id="new", season=self.team.season, state=self.team.state,
            region=self.team.region, school_name="Not selected",
        )
        request = RequestFactory().post(self.changelist)
        request.user = staff_user("admin@example.org", "circus-admins")
        selection = Team.objects.filter(school_name=self.team.school_name)
        lock_seasons = services.lock_seasons

        def acquire_and_change_filter(season_ids):
            lock_seasons(season_ids)
            Team.objects.filter(pk=newcomer.pk).update(school_name=self.team.school_name)
            Team.objects.filter(pk=self.team.pk).update(school_name="No longer matches")

        with patch.object(services, "lock_seasons", side_effect=acquire_and_change_filter):
            admin.site.get_model_admin(Team).delete_queryset(request, selection)
        self.assertEqual(set(Team.objects.values_list("pk", flat=True)), {newcomer.pk})
