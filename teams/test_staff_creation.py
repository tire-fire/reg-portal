from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import RoleMapping
from core.models import Region, RegionSchedule, Season, TeamState

from .models import Team
from .tests import OVERLONG_TEAM_EMAIL, west_organizer


class StaffTeamCreationTests(TestCase):
    def setUp(self):
        self.client.force_login(west_organizer())
        self.season = Season.current()
        self.region = Region.objects.get(code="western")
        self.add_url = reverse("admin:teams_team_add")
        self.data = {
            "school_name": "Lincoln University", "region": self.region.pk,
            "captain_name": "Casey Captain", "captain_email": "captain@example.edu",
            "coach_name": "First Coach", "coach_email": "first@example.edu",
        }

    def set_coach_rules(self, minimum, maximum, *, region=None):
        RegionSchedule.objects.update_or_create(
            season=self.season, region=region or self.region,
            defaults={"min_coaches": minimum, "max_coaches": maximum},
        )

    def post(self, **overrides):
        return self.client.post(self.add_url, {**self.data, **overrides})

    def test_creates_all_required_coaches_and_invites_them_in_custom_initial_state(self):
        self.set_coach_rules(3, 3)
        TeamState.objects.filter(is_initial=True).update(is_initial=False)
        initial = TeamState.objects.create(name="Awaiting review", slug="awaiting-review", is_initial=True)

        page = self.client.get(self.add_url)
        self.assertContains(page, f"Create a team for the {self.season.name} season.")
        self.assertContains(page, "3 coaches")
        self.assertContains(page, 'name="coach_email"')
        self.assertContains(page, 'name="coach_email_3"')

        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(
                coach_name_2="Second Coach", coach_email_2="second@example.edu",
                coach_name_3="Third Coach", coach_email_3="third@example.edu", send_invites="on",
            )
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertEqual(team.state, initial)
        self.assertCountEqual(
            [(coach.full_name, coach.email) for coach in team.coaches],
            [("First Coach", "first@example.edu"), ("Second Coach", "second@example.edu"),
             ("Third Coach", "third@example.edu")],
        )
        self.assertCountEqual(
            [message.to[0] for message in mail.outbox],
            ["captain@example.edu", "first@example.edu", "second@example.edu", "third@example.edu"],
        )

    def test_blank_rows_do_not_satisfy_region_minimum(self):
        self.set_coach_rules(2, 3)
        response = self.post(coach_name_2="  ", coach_email_2="")
        self.assertContains(response, "A team needs at least 2 coaches.")
        self.assertFalse(Team.objects.exists())

    def test_partial_coach_pairs_are_rejected_even_if_coaches_are_optional(self):
        self.set_coach_rules(0, 2)
        response = self.post(coach_name="", coach_name_2="Second Coach")
        self.assertFormError(response.context["form"], "coach_name", "Enter a name for this coach.")
        self.assertFormError(response.context["form"], "coach_email_2", "Enter an email for this coach.")
        self.assertFalse(Team.objects.exists())

    def test_additional_coach_email_must_be_valid_and_unique(self):
        self.set_coach_rules(1, 2)
        invalid = self.post(coach_name_2="Second Coach", coach_email_2="not-an-email")
        self.assertFormError(invalid.context["form"], "coach_email_2", "Enter a valid email address.")
        duplicate = self.post(coach_name_2="Second Coach", coach_email_2="FIRST@example.edu")
        self.assertContains(duplicate, "Each person on the team needs a different email address.")
        self.assertFalse(Team.objects.exists())

        response = self.post(coach_name_2="Second Coach", coach_email_2="second@example.edu")
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertCountEqual([coach.email for coach in team.coaches], ["first@example.edu", "second@example.edu"])

    def test_overlong_captain_coach_and_stale_coach_emails_are_field_errors(self):
        self.set_coach_rules(1, 1)
        response = self.post(
            captain_email=OVERLONG_TEAM_EMAIL,
            coach_email=OVERLONG_TEAM_EMAIL,
            coach_name_2="Extra Coach",
            coach_email_2=OVERLONG_TEAM_EMAIL,
        )
        for field in ("captain_email", "coach_email", "coach_email_2"):
            self.assertFormError(
                response.context["form"], field, "Ensure this value has at most 254 characters (it has 255).",
            )
        self.assertFalse(Team.objects.exists())

    def test_region_limit_applies_even_when_another_region_allows_more_coaches(self):
        self.set_coach_rules(1, 1)
        southwest = Region.objects.get(code="southwest")
        RoleMapping.objects.get(group_name="circus-org-west").regions.add(southwest)
        self.set_coach_rules(1, 2, region=southwest)
        second = {"coach_name_2": "Second Coach", "coach_email_2": "second@example.edu"}
        self.assertContains(self.client.get(self.add_url), 'name="coach_email_2"')
        self.set_coach_rules(1, 1, region=southwest)
        response = self.post(**second)
        self.assertContains(response, "A team can have at most 1 coach.")
        self.assertContains(response, 'name="coach_email_2" value="second@example.edu"')
        self.assertFalse(Team.objects.exists())
        response = self.post(coach_name="", coach_email="", **second)
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertEqual([coach.email for coach in team.coaches], ["second@example.edu"])

    @override_settings(DATA_UPLOAD_MAX_NUMBER_FIELDS=64)
    def test_sparse_stale_coach_row_uses_current_rules_and_can_be_corrected(self):
        self.set_coach_rules(1, 17)
        self.assertContains(self.client.get(self.add_url), 'name="coach_email_17"')
        self.set_coach_rules(1, 1)

        stale = {"coach_name_17": "Last Coach", "coach_email_17": "last@example.edu"}
        response = self.post(**stale)
        self.assertContains(response, "A team can have at most 1 coach.")
        self.assertContains(response, 'name="coach_email_17" value="last@example.edu"')
        self.assertNotContains(response, 'name="coach_email_16"')
        self.assertFalse(Team.objects.exists())

        response = self.post(coach_name="", coach_email="", **stale)
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertEqual([coach.email for coach in team.coaches], ["last@example.edu"])

    def test_creates_a_team_without_coaches_when_region_does_not_allow_them(self):
        self.set_coach_rules(0, 0)
        self.assertNotContains(self.client.get(self.add_url), 'name="coach_email"')
        data = {key: value for key, value in self.data.items() if not key.startswith("coach_")}
        response = self.client.post(self.add_url, data)
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertEqual(list(team.coaches), [])

    def test_add_get_and_post_explain_no_current_season(self):
        Season.objects.filter(pk=self.season.pk).update(is_current=False)
        for response in (self.client.get(self.add_url), self.post(send_invites="on")):
            self.assertContains(response, "Select a current season before adding teams.")
            self.assertNotContains(response, 'name="coach_email"')
        self.assertFalse(Team.objects.exists())

    def test_deactivated_organizer_region_blocks_add_and_import(self):
        Region.objects.filter(pk=self.region.pk).update(active=False)
        for url in (self.add_url, reverse("admin:teams_team_import_csv")):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_export_without_current_season_returns_to_team_list_with_message(self):
        Season.objects.filter(pk=self.season.pk).update(is_current=False)
        response = self.client.get(reverse("admin:teams_team_export_all_csv"), follow=True)
        self.assertRedirects(response, reverse("admin:teams_team_changelist"))
        self.assertContains(response, "Select a current season before exporting teams.")
