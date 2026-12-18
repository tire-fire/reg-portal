from concurrent.futures import Future, ThreadPoolExecutor
from io import StringIO
from time import monotonic, sleep

from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature

from core.models import AuditEvent, Region, Season, TeamState
from documents.models import PendingFileDeletion
from teams.models import Team, TeamMember
from teams.services import add_member, lock_seasons


class ErasureCommandTests(TestCase):
    def test_confirming_an_unknown_email_reports_nothing_to_erase(self):
        output = StringIO()
        call_command("privacy_erase", "unknown@example.edu", "--yes", stdout=output)
        self.assertEqual(output.getvalue(), "No matching database records for unknown@example.edu.\n")

    def test_empty_retry_still_reports_pending_storage_cleanup(self):
        PendingFileDeletion.objects.create(name="documents/season/team/document.pdf")
        for yes in (False, True):
            output, warnings = StringIO(), StringIO()
            call_command("privacy_erase", "removed@example.edu", yes=yes, stdout=output, stderr=warnings)
            self.assertIn("No matching database records", output.getvalue())
            self.assertIn("retry_file_deletions", warnings.getvalue())


@skipUnlessDBFeature("has_select_for_no_key_update")
class ConcurrentErasureTests(TransactionTestCase):
    serialized_rollback = True

    def _wait_for_lock(self, worker, backend_pid):
        pid = backend_pid.result(timeout=5)
        deadline = monotonic() + 5
        with connection.cursor() as cursor:
            while monotonic() < deadline:
                cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                if cursor.fetchone()[0]:
                    return
                if worker.done():
                    worker.result()
                    break
                sleep(0.01)
        self.fail("Privacy command did not wait for the season lock")

    def test_promotion_while_purge_waits_cancels_deletion(self):
        season = Season.objects.create(name="Promotion test", code="PRO")
        backend_pid = Future()

        def purge():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    backend_pid.set_result(cursor.fetchone()[0])
                call_command("privacy_purge_season", season.code, "--yes", stdout=StringIO())
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Season.objects.filter(is_current=True).update(is_current=False)
                Season.objects.filter(pk=season.pk).update(is_current=True)
                worker = pool.submit(purge)
                self._wait_for_lock(worker, backend_pid)
            with self.assertRaisesMessage(CommandError, "Purge only past seasons"):
                worker.result(timeout=5)
        self.assertFalse(AuditEvent.objects.filter(kind="privacy.purged").exists())

    def test_confirmed_erasure_includes_membership_added_while_waiting(self):
        season = Season.objects.create(name="Erasure test historical season", code="ER01")
        team = Team.objects.create(
            season=season,
            team_id="CER01-23456",
            school_name="Erasure test school",
            region=Region.objects.get(code="western"),
            state=TeamState.objects.get(slug="pending"),
        )
        email = "late-member@example.edu"
        backend_pid = Future()

        def erase():
            try:
                output = StringIO()
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '10s'")
                        cursor.execute("SELECT pg_backend_pid()")
                        backend_pid.set_result(cursor.fetchone()[0])
                    call_command("privacy_erase", email, "--yes", stdout=output)
                return output.getvalue()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                lock_seasons([season.pk])
                erasure = pool.submit(erase)
                self._wait_for_lock(erasure, backend_pid)
                late_member = add_member(team, full_name="Late Member", email=email)
            output = erasure.result(timeout=5)

        self.assertEqual(output.splitlines(), [
            f"- Remove Late Member from {team.team_id} and delete their documents",
            "- Remove the email from 1 timeline entry",
            "Database records erased.",
        ])
        self.assertFalse(TeamMember.objects.filter(pk=late_member.pk).exists())
