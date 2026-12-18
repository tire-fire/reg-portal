from concurrent.futures import Future, ThreadPoolExecutor
from time import monotonic, sleep
from unittest.mock import patch

from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature

from accounts.models import User
from core import csv_tools
from core.csv_specs import RegionCsv
from core.models import Region, Season

from . import csv_import
from .models import Team
from .services import TeamRuleError


CSV = (
    "team,school_name,region,role,name,email\n"
    "alpha,Alpha College,csv-test,captain,Alex Captain,alex@example.org\n"
    "alpha,,,coach,Chris Coach,chris@example.org\n"
)


class CsvImportScreeningTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.season = Season.current()
        cls.region = Region.objects.create(code="csv-test", name="CSV Region")
        cls.schedule = cls.season.region_schedules.create(region=cls.region, min_coaches=1, max_coaches=2)
        cls.staff = User.objects.create_superuser(email="organizer@example.org", password=None)

    def test_confirmation_rejects_season_changed_during_group_screening(self):
        build = csv_import.build

        def switch_after_build(*args):
            result = build(*args)
            Season.objects.filter(pk=self.season.pk).update(is_current=False)
            Season.objects.create(name="Next CSV season", code="CSV27", is_current=True)
            return result

        with patch.object(csv_import, "build", side_effect=switch_after_build):
            with self.assertRaisesMessage(TeamRuleError, csv_import.PREVIEW_EXPIRED):
                csv_import.run(self.season, CSV, staff=self.staff, commit=True)
        self.assertFalse(Team.objects.exists())

    def test_deactivated_region_skips_only_affected_candidates(self):
        other = Region.objects.create(code="csv-other", name="Other CSV Region")
        self.season.region_schedules.create(region=other, min_coaches=1, max_coaches=2)
        text = CSV + (
            "beta,Beta College,csv-other,captain,Bea Captain,bea@example.org\n"
            "beta,,,coach,Ben Coach,ben@example.org\n"
        )
        build = csv_import.build

        def close_after_screening(key, rows, season):
            result = build(key, rows, season)
            if key == "beta":
                Region.objects.filter(pk=other.pk).update(active=False)
            return result

        with patch.object(csv_import, "build", side_effect=close_after_screening):
            first, second = csv_import.run(self.season, text, staff=self.staff, commit=True)
        self.assertFalse(first.errors)
        self.assertIn("no longer available", second.errors[0])
        self.assertEqual(Team.objects.get().region, self.region)

    def test_confirmation_uses_updated_rules_for_screened_candidates(self):
        build = csv_import.build

        def tighten_after_build(*args):
            result = build(*args)
            self.season.region_schedules.filter(pk=self.schedule.pk).update(min_coaches=2)
            return result

        with patch.object(csv_import, "build", side_effect=tighten_after_build):
            result, = csv_import.run(self.season, CSV, staff=self.staff, commit=True)
        self.assertIn("A team needs at least 2 coaches.", result.errors)
        self.assertFalse(Team.objects.exists())


@skipUnlessDBFeature("has_select_for_no_key_update")
class CsvImportLockTests(TransactionTestCase):
    serialized_rollback = True

    def test_reverse_region_csv_does_not_deadlock_with_team_import(self):
        Season.objects.filter(is_current=True).update(is_current=False)
        season = Season.objects.create(name="CSV Lock Season", code="LOCK", is_current=True)
        lower = Region.objects.create(code="csv-test", name="Z CSV Region")
        higher = Region.objects.create(code="csv-other", name="A CSV Region")
        for region in (lower, higher):
            season.region_schedules.create(region=region, min_coaches=1, max_coaches=2)
        staff = User.objects.create_superuser(email="organizer@example.org", password=None)
        team_text = CSV + (
            "beta,Beta College,csv-other,captain,Bea Captain,bea@example.org\n"
            "beta,,,coach,Ben Coach,ben@example.org\n"
        )
        region_text = "code,name\ncsv-other,Higher updated\nCSV-TEST,Lower updated\n"
        backend_pid = Future()

        def import_regions():
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '10s'")
                        cursor.execute("SELECT pg_backend_pid()")
                        backend_pid.set_result(cursor.fetchone()[0])
                    return csv_tools.run(RegionCsv(None, None), region_text, commit=True)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic(), connection.cursor() as cursor:
                # Model the team import's lock order, pausing after its first region lock.
                Season.objects.select_for_update().get(pk=season.pk)
                Region.objects.select_for_update(no_key=True).get(pk=lower.pk)
                worker = pool.submit(import_regions)
                pid = backend_pid.result(timeout=5)
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    if cursor.fetchone()[0]:
                        break
                    if worker.done():
                        worker.result()
                        self.fail("Regions import finished without waiting for the team transaction")
                    sleep(0.01)
                else:
                    self.fail("Regions import did not wait for the team transaction")
                # Without prelocking, the Regions import would now hold the higher
                # PK while waiting for the lower one, blocking the team import.
                cursor.execute("SET LOCAL lock_timeout = '1s'")
                teams = csv_import.run(season, team_text, staff=staff, commit=True, send_invites=False)
                self.assertEqual([result.errors for result in teams], [[], []])
            regions = worker.result(timeout=5)

        self.assertEqual([result.errors for result in regions], [[], []])
        self.assertEqual(
            dict(Region.objects.filter(pk__in=(lower.pk, higher.pk)).values_list("pk", "name")),
            {lower.pk: "Lower updated", higher.pk: "Higher updated"},
        )
        self.assertCountEqual(
            Team.objects.filter(season=season).values_list("region_id", flat=True),
            [lower.pk, higher.pk],
        )

    def test_rejected_groups_do_not_wait_for_an_unrelated_season_write(self):
        Season.objects.filter(is_current=True).update(is_current=False)
        season = Season.objects.create(name="CSV Lock Season", code="LOCK", is_current=True)
        region = Region.objects.create(code="csv-test", name="CSV Region")
        season.region_schedules.create(region=region, min_coaches=1, max_coaches=2)
        staff = User.objects.create_superuser(email="organizer@example.org", password=None)
        viewer = User.objects.create_user(email="viewer@example.org")

        # Hold the season lock on a different connection, the way a roster edit would.
        other = connection.copy()
        try:
            other.set_autocommit(False)
            table = connection.ops.quote_name(Season._meta.db_table)
            with other.cursor() as cursor:
                cursor.execute(f"SELECT id FROM {table} WHERE id = %s FOR UPDATE", [season.pk])
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '500ms'")
                invalid, = csv_import.run(season, CSV.replace("Alex Captain", ""), staff=staff)
                denied, = csv_import.run(season, CSV, staff=viewer, commit=True)
            self.assertIn("Row 2: no name.", invalid.errors)
            self.assertIn("You can't add teams to CSV Region.", denied.errors)
        finally:
            other.close()
