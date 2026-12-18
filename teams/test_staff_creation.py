from urllib.parse import urlencode

from django.core import mail
from django.test import TestCase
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

    def test_high_optional_limit_keeps_other_region_usable(self):
        self.set_coach_rules(1, 1)
        southwest = Region.objects.get(code="southwest")
        RoleMapping.objects.get(group_name="circus-org-west").regions.add(southwest)
        self.set_coach_rules(1, 500, region=southwest)

        page = self.client.get(self.add_url)
        self.assertContains(page, 'name="coach_email_10"')
        self.assertNotContains(page, 'name="coach_email_11"')
        self.assertNotContains(page, 'name="coach_email_500"')
        expanded = self.post(
            add_coach_rows="1", region=southwest.pk, school_name="", captain_email="unfinished",
            coach_name_10="Tenth Coach", coach_email_10="tenth@example.edu",
        )
        self.assertContains(expanded, 'name="coach_email_20"')
        self.assertNotContains(expanded, 'name="coach_email_21"')
        self.assertContains(expanded, 'name="coach_email_10" value="tenth@example.edu"')
        self.assertContains(expanded, 'name="captain_email" value="unfinished"')
        self.assertNotContains(expanded, "This field is required.")
        self.assertNotContains(expanded, "Enter a valid email address.")
        self.assertFalse(Team.objects.exists())

        rejected = self.post(coach_name_2="Second Coach", coach_email_2="second@example.edu")
        self.assertContains(rejected, "A team can have at most 1 coach.")
        self.assertFalse(Team.objects.exists())

        response = self.post(**{f"coach_email_{i}": "" for i in range(2, 11)})
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertEqual(team.region, self.region)

    def test_legacy_coach_limit_expansion_stays_under_browser_post_budget(self):
        self.set_coach_rules(1, 1000)
        fields = {
            "school_city": "Portland", "school_state": "OR", "captain_is_graduate": "on",
            "allow_same_school": "on", "csrfmiddlewaretoken": "unused",
        }
        for number in range(2, 991):
            fields.update({f"coach_name_{number}": "", f"coach_email_{number}": ""})
        fields.update(coach_name_990="Last coach", coach_email_990="last@example.edu")
        draft = self.post(add_coach_rows="1", **fields)
        self.assertContains(draft, "fit as many coach rows as the regional rules allow")
        self.assertContains(draft, 'name="coach_email_990" value="last@example.edu"')
        self.assertNotContains(draft, 'name="add_coach_rows"')

        form = draft.context["form"]
        self.assertGreater(len(form.coach_fields), 990)
        rendered = dict.fromkeys(form.fields, "")
        rendered.update(fields, **self.data, coach_row_limit=form.coach_row_limit)
        response = self.client.post(
            self.add_url, urlencode(rendered), content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(response.status_code, 302)
        self.assertCountEqual(
            [coach.email for coach in Team.objects.get().coaches], ["first@example.edu", "last@example.edu"],
        )

    def test_keeps_submitted_high_row_without_allocating_sparse_rows(self):
        self.set_coach_rules(1, 500)
        data = {"coach_name_500": "Last Coach", "coach_email_500": "last@example.edu"}
        response = self.post(**data, coach_email_100000000="outside@example.edu")
        self.assertContains(response, "The available coach fields have changed.")
        self.assertContains(response, 'name="coach_email_500" value="last@example.edu"')
        self.assertNotContains(response, 'name="coach_email_499"')
        self.assertFalse(Team.objects.exists())

        response = self.post(**data)
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertCountEqual(
            [coach.email for coach in team.coaches], ["first@example.edu", "last@example.edu"],
        )

    def test_overlong_captain_coach_and_extra_coach_emails_are_field_errors(self):
        self.set_coach_rules(1, 500)
        response = self.post(
            captain_email=OVERLONG_TEAM_EMAIL,
            coach_email=OVERLONG_TEAM_EMAIL,
            coach_name_11="Extra Coach",
            coach_email_11=OVERLONG_TEAM_EMAIL,
        )
        for field in ("captain_email", "coach_email", "coach_email_11"):
            self.assertFormError(
                response.context["form"], field, "Ensure this value has at most 254 characters (it has 255).",
            )
        self.assertFalse(Team.objects.exists())

    def test_stale_second_row_survives_over_limit_retry_and_can_be_the_only_coach(self):
        self.set_coach_rules(1, 1)
        second_coach = {"coach_name_2": "Second Coach", "coach_email_2": "second@example.edu"}
        response = self.post(**second_coach)
        self.assertContains(response, "A team can have at most 1 coach.")
        self.assertContains(response, 'name="coach_name_2" value="Second Coach"')
        self.assertContains(response, 'name="coach_email_2" value="second@example.edu"')
        self.assertFalse(Team.objects.exists())

        response = self.post(coach_name="", coach_email="", **second_coach)
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertEqual([(coach.full_name, coach.email) for coach in team.coaches], [
            ("Second Coach", "second@example.edu"),
        ])

    def test_stale_high_row_survives_with_signed_bound_but_rejects_tampering(self):
        self.set_coach_rules(1, 500)
        high_coach = {"coach_name_500": "Last Coach", "coach_email_500": "last@example.edu"}
        draft = self.post(add_coach_rows="1", **high_coach)
        token = draft.context["form"].coach_row_limit
        self.assertContains(draft, f'name="coach_row_limit" value="{token}"')
        self.set_coach_rules(1, 1)

        forged = self.post(coach_row_limit=f"{token}x", **high_coach)
        self.assertContains(forged, "The available coach fields have changed.")
        self.assertNotContains(forged, 'name="coach_email_500"')

        retry = self.post(coach_row_limit=token, **high_coach)
        self.assertContains(retry, "A team can have at most 1 coach.")
        self.assertContains(retry, 'name="coach_email_500" value="last@example.edu"')
        self.assertNotContains(retry, 'name="coach_email_499"')
        self.assertFalse(Team.objects.exists())

        token = retry.context["form"].coach_row_limit
        self.assertContains(retry, f'name="coach_row_limit" value="{token}"')
        response = self.post(coach_name="", coach_email="", coach_row_limit=token, **high_coach)
        team = Team.objects.get()
        self.assertRedirects(response, reverse("admin:teams_team_change", args=[team.pk]))
        self.assertEqual([coach.email for coach in team.coaches], ["last@example.edu"])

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
