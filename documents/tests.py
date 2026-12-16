import os
import shutil
import tempfile
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, IntegrityError, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from accounts.models import RoleMapping
from core.models import Region, RegionSchedule, Season
from teams import services as team_services
from teams.models import Team, TeamMember
from teams.services import TeamRuleError
from teams.tests import PASSWORD, links_in, path_of, registration, staff_user

from . import services
from .models import Document, DocumentType, PendingFileDeletion, private_storage

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def pdf(name="resume.pdf", content=PDF):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


class PrivateMediaMixin:
    def setUp(self):
        super().setUp()
        cache.clear()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.media)
        self.override.enable()
        private_storage._setup()

    def tearDown(self):
        self.override.disable()
        private_storage._setup()
        shutil.rmtree(self.media, ignore_errors=True)
        super().tearDown()


def west():
    return Region.objects.get(code="western")


def set_schedule(season, region, **fields):
    """Fill in the region's seeded schedule (every CCDC region has one)."""
    schedule, _ = RegionSchedule.objects.update_or_create(season=season, region=region, defaults=fields)
    return schedule


class RegionRulesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.season = Season.current()
        self.schedule = set_schedule(
            self.season, west(), max_members=8, max_alternates=4,
            max_graduates=2, one_team_per_school=True,
        )

    def member(self, n, alternate=False, graduate=False):
        return (f"Student {n}", f"s{n}@example.edu", None, {}, alternate, graduate)

    def test_ccdc_limits(self):
        reg = registration(members=tuple(self.member(i) for i in range(7))
                           + tuple(self.member(10 + i, alternate=True) for i in range(4)))
        team = team_services.register_team(self.season, reg)
        self.assertEqual(sum(1 for m in team.roster if m.is_alternate), 4)
        with self.assertRaisesMessage(TeamRuleError, "at most 4 alternates"):
            team_services.add_member(team, full_name="X", email="x@example.edu", is_alternate=True)
        with self.assertRaisesMessage(TeamRuleError, "at most 8 competitors"):
            team_services.add_member(team, full_name="X", email="x@example.edu")

    def test_graduate_limit(self):
        reg = registration(captain_is_graduate=True,
                           members=(self.member(1, graduate=True), self.member(2, graduate=True)))
        with self.assertRaisesMessage(TeamRuleError, "at most 2 graduate"):
            team_services.register_team(self.season, reg)

    def test_one_team_per_school_is_enforced(self):
        team_services.register_team(self.season, registration())
        with self.assertRaisesMessage(TeamRuleError, "one team per school"):
            team_services.register_team(self.season, registration(
                captain_email="b@example.edu", coach_email="c@example.edu"))

    def test_closed_region_is_not_offered(self):
        self.schedule.registration_closes = timezone.now() - timedelta(days=1)
        self.schedule.save()
        page = self.client.get(reverse("teams:register"))
        regions = list(page.context["form"].fields["region"].queryset)
        self.assertNotIn(west(), regions)
        with self.assertRaisesMessage(TeamRuleError, "closed"):
            team_services.register_team(self.season, registration())

    def test_region_leader_edits_only_their_schedule(self):
        mapping = RoleMapping.objects.create(group_name="circus-org-west", role="organizer")
        mapping.regions.add(west())
        east = Region.objects.get(code="eastern")
        other = RegionSchedule.objects.create(season=self.season, region=east)
        self.client.force_login(staff_user("west@wccomps.org", "circus-org-west"))
        listing = self.client.get(reverse("admin:core_regionschedule_changelist"))
        self.assertContains(listing, "Western")
        self.assertEqual(
            self.client.get(reverse("admin:core_regionschedule_change", args=[other.pk])).status_code, 302
        )


class RosterOverrideTests(TestCase):
    def setUp(self):
        cache.clear()
        self.season = Season.current()
        self.team = team_services.register_team(self.season, registration())
        self.captain = self.team.captain.user
        self.schedule = set_schedule(
            self.season, west(), roster_deadline=timezone.now() - timedelta(hours=1)
        )

    def test_deadline_locks_and_reopen_unlocks(self):
        self.assertFalse(team_services.can_edit_roster(self.captain, self.team))
        with self.captureOnCommitCallbacks(execute=True):
            team_services.set_roster_override(
                self.team, Team.RosterOverride.OPEN, until=timezone.now() + timedelta(days=2), reason="Late add"
            )
        self.assertTrue(team_services.can_edit_roster(self.captain, self.team))
        self.assertIn("Roster update", mail.outbox[-1].subject)
        self.assertTrue(self.team.events.filter(kind="roster.override", message__contains="Late add").exists())

    def test_reopen_expires(self):
        team_services.set_roster_override(
            self.team, Team.RosterOverride.OPEN, until=timezone.now() - timedelta(minutes=1)
        )
        self.assertFalse(team_services.can_edit_roster(self.captain, self.team))

    def test_lock_beats_open_deadline(self):
        self.schedule.roster_deadline = timezone.now() + timedelta(days=5)
        self.schedule.save()
        self.assertTrue(team_services.can_edit_roster(self.captain, self.team))
        team_services.set_roster_override(self.team, Team.RosterOverride.LOCKED)
        self.assertFalse(team_services.can_edit_roster(self.captain, self.team))

    def test_admin_reopen_page(self):
        self.client.force_login(staff_user("admin@wccomps.org", "circus-admins"))
        until = timezone.localtime() + timedelta(days=3)
        response = self.client.post(reverse("admin:teams_team_roster", args=[self.team.pk]), {
            "override": "open", "until_0": until.strftime("%Y-%m-%d"), "until_1": until.strftime("%H:%M"),
            "reason": "Swap a student",
        })
        self.assertEqual(response.status_code, 302)
        self.team.refresh_from_db()
        self.assertEqual(self.team.roster_override, "open")
        self.assertIsNotNone(self.team.roster_open_until)


class DocumentTests(PrivateMediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.season = Season.current()
        self.team = team_services.register_team(self.season, registration(
            members=(("Ana Ruiz", "ana@example.edu", None, {}),)))
        self.ana = self.team.members.get(email="ana@example.edu")
        self.resume = DocumentType.objects.create(name="Resume", required=True)
        self.release = DocumentType.objects.create(name="Media release", required=True, viewers_can_see=True)
        self.client.force_login(self.team.captain.user)
        self.url = reverse("documents:team", args=[self.team.team_id])

    def upload(self, doc_type, member, file=None):
        return self.client.post(self.url, {"doc_type": doc_type.pk, "member": member.pk if member else "",
                                           "file": file or pdf()})

    def test_captain_uploads_for_student_and_checklist(self):
        labels = dict(team_services.checklist(self.team))
        self.assertTrue(any("Required documents" in k and not v for k, v in labels.items()))
        self.upload(self.resume, self.ana)
        doc = Document.objects.get(member=self.ana, doc_type=self.resume)
        self.assertEqual(doc.uploaded_via, "team")
        self.assertTrue(doc.file.name.endswith(".pdf"))
        self.assertNotIn("resume", doc.file.name)  # stored under a random name
        response = self.client.get(reverse("documents:download", args=[doc.pk]))
        self.assertEqual(b"".join(response.streaming_content), PDF)
        self.assertIn("attachment", response["Content-Disposition"])

    def test_rejects_non_pdf(self):
        self.upload(self.resume, self.ana, pdf("resume.pdf", b"MZ\x90\x00 not a pdf"))
        self.assertFalse(Document.objects.exists())
        self.upload(self.resume, self.ana, pdf("resume.docx"))
        self.assertFalse(Document.objects.exists())

    def test_replace_keeps_history(self):
        self.upload(self.resume, self.ana)
        self.upload(self.resume, self.ana)
        self.assertEqual(Document.objects.filter(member=self.ana).count(), 2)
        self.assertEqual(Document.objects.filter(member=self.ana, is_current=True).count(), 1)

    def test_database_rejects_second_current_document_in_each_slot(self):
        team_type = DocumentType.objects.create(name="Team form", applies_to=DocumentType.AppliesTo.TEAM)
        for doc_type, member in [(self.resume, self.ana), (team_type, None)]:
            with self.subTest(doc_type=doc_type):
                current = services.store(self.team, doc_type, member, pdf())
                current.pk = None
                with self.assertRaises(IntegrityError), transaction.atomic():
                    current.save(force_insert=True)

    def test_upload_link_for_student(self):
        self.client.post(reverse("documents:send_link", args=[self.team.team_id, self.ana.pk]))
        link = path_of(links_in(mail.outbox[-1])[0])
        self.client.logout()
        page = self.client.get(link)
        self.assertContains(page, "Ana Ruiz")
        self.assertContains(page, "Media release")
        self.client.post(link, {"doc_type": self.release.pk, "file": pdf()})
        doc = Document.objects.get(member=self.ana, doc_type=self.release)
        self.assertEqual(doc.uploaded_via, "link")
        # The link can't upload for someone else.
        self.client.post(link, {"doc_type": self.resume.pk, "member": self.team.captain.pk, "file": pdf()})
        self.assertFalse(Document.objects.filter(member=self.team.captain).exists())
        # A changed email kills the link.
        self.ana.email = "ana.new@example.edu"
        self.ana.save()
        self.assertEqual(self.client.get(link).status_code, 400)

    def test_link_respects_roster_deadline(self):
        set_schedule(self.season, west(),
                     roster_deadline=timezone.now() - timedelta(hours=1))
        token = services.make_link_token(self.ana)
        self.client.logout()
        self.client.post(reverse("documents:link", args=[token]), {"doc_type": self.release.pk, "file": pdf()})
        self.assertFalse(Document.objects.exists())

    def test_staff_visibility_and_review(self):
        self.upload(self.resume, self.ana)
        self.upload(self.release, self.ana)
        resume = Document.objects.get(doc_type=self.resume)
        self.client.force_login(staff_user("view@wccomps.org", "circus-viewers"))
        self.assertEqual(self.client.get(reverse("documents:download", args=[resume.pk])).status_code, 403)
        listing = self.client.get(reverse("admin:documents_document_changelist"))
        self.assertContains(listing, "Media release")
        self.assertNotContains(listing, ">Resume<")
        admin = staff_user("admin@wccomps.org", "circus-admins")
        with self.captureOnCommitCallbacks(execute=True):
            services.review(resume, Document.Status.REJECTED, note="Use your full name", actor=admin)
            self.assertFalse(mail.outbox)
        team_mail, student_mail = mail.outbox
        self.assertCountEqual(team_mail.to, ["captain@example.edu", "coach@example.edu"])
        self.assertEqual([path_of(link) for link in links_in(team_mail)], [self.url])
        self.assertEqual(student_mail.to, [self.ana.email])
        for message in mail.outbox:
            self.assertIn("needs a new upload", message.subject)
            self.assertIn("Use your full name", message.body)
        student_link, = links_in(student_mail)
        self.client.logout()
        self.assertContains(self.client.get(path_of(student_link)), "Ana Ruiz")

    def test_failed_contact_email_does_not_suppress_student_link(self):
        resume = services.store(self.team, self.resume, self.ana, pdf())
        send = services.send_system_email

        def deliver(recipients, *args):
            if self.team.captain.email in recipients:
                raise ConnectionError("Contact delivery failed")
            return send(recipients, *args)

        with patch.object(services, "send_system_email", deliver), self.assertLogs(level="ERROR"):
            with self.captureOnCommitCallbacks(execute=True):
                services.review(resume, Document.Status.REJECTED)
        message, = mail.outbox
        self.assertEqual(message.to, [self.ana.email])
        self.assertContains(self.client.get(path_of(links_in(message)[0])), "Ana Ruiz")

    def test_rejection_of_captains_document_only_sends_team_link(self):
        resume = services.store(self.team, self.resume, self.team.captain, pdf())
        with self.captureOnCommitCallbacks(execute=True):
            services.review(resume, Document.Status.REJECTED)
        message, = mail.outbox
        self.assertCountEqual(message.to, ["captain@example.edu", "coach@example.edu"])
        self.assertEqual([path_of(link) for link in links_in(message)], [self.url])

    def test_review_of_replaced_upload_does_not_email(self):
        old = services.store(self.team, self.resume, self.ana, pdf())
        current = services.store(self.team, self.resume, self.ana, pdf())
        with self.captureOnCommitCallbacks(execute=True):
            services.review(old, Document.Status.REJECTED)
        self.assertFalse(mail.outbox)
        old.refresh_from_db()
        current.refresh_from_db()
        self.assertFalse(old.is_current)
        self.assertEqual(old.status, Document.Status.REJECTED)
        self.assertTrue(current.is_current)
        self.assertEqual(current.status, Document.Status.SUBMITTED)

    def test_replacement_before_commit_suppresses_queued_rejection(self):
        original = services.store(self.team, self.resume, self.ana, pdf())
        with self.captureOnCommitCallbacks(execute=True):
            services.review(original, Document.Status.REJECTED)
            services.store(self.team, self.resume, self.ana, pdf())
        self.assertFalse(mail.outbox)

    def test_rolled_back_review_does_not_email(self):
        original = services.store(self.team, self.resume, self.ana, pdf())
        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            services.review(original, Document.Status.REJECTED)
            transaction.set_rollback(True)
        self.assertFalse(mail.outbox)
        original.refresh_from_db()
        self.assertEqual(original.status, Document.Status.SUBMITTED)

    def test_resume_book_zip(self):
        self.upload(self.resume, self.ana)
        self.client.force_login(staff_user("admin@wccomps.org", "circus-admins"))
        response = self.client.post(reverse("admin:documents_document_changelist"), {
            "action": "download_zip", "_selected_action": list(Document.objects.values_list("pk", flat=True)),
        })
        import io
        import zipfile

        archive = zipfile.ZipFile(io.BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(len(archive.namelist()), 1)
        self.assertIn("Ana Ruiz - Resume.pdf", archive.namelist()[0])

    def test_files_deleted_with_member(self):
        self.upload(self.resume, self.ana)
        path = Document.objects.get().file.path
        with self.captureOnCommitCallbacks(execute=True):
            team_services.remove_member(self.ana)
            self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(path))

    def test_storage_failure_is_retryable_after_commit(self):
        from django.core.management import call_command

        self.upload(self.resume, self.ana)
        doc = Document.objects.get()
        path = doc.file.path
        with patch.object(private_storage, "delete", side_effect=OSError("Unavailable")), self.assertLogs(level="ERROR"):
            with self.captureOnCommitCallbacks(execute=True):
                doc.delete()
        self.assertFalse(Document.objects.exists())
        self.assertTrue(os.path.exists(path))
        self.assertEqual(PendingFileDeletion.objects.get().name, doc.file.name)
        call_command("retry_file_deletions")
        self.assertFalse(os.path.exists(path))
        self.assertFalse(PendingFileDeletion.objects.exists())

    def test_missing_volume_preserves_one_retry_for_duplicate_deletions(self):
        from django.core.management import call_command

        doc = services.store(self.team, self.resume, self.ana, pdf())
        path = doc.file.path
        offline = self.media + ".offline"
        os.rename(self.media, offline)
        try:
            with self.assertLogs(level="ERROR"), self.captureOnCommitCallbacks(execute=True):
                doc.delete()
                PendingFileDeletion.schedule(doc.file, "default")
            self.assertEqual(PendingFileDeletion.objects.get().name, doc.file.name)
        finally:
            os.rename(offline, self.media)
        self.assertTrue(os.path.exists(path))
        call_command("retry_file_deletions")
        self.assertFalse(os.path.exists(path))
        self.assertFalse(PendingFileDeletion.objects.exists())

    def test_files_kept_when_member_removal_rolls_back(self):
        doc = services.store(self.team, self.resume, self.ana, pdf())
        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            team_services.remove_member(self.ana)
            transaction.set_rollback(True)
        doc.refresh_from_db()
        with doc.file.open("rb") as handle:
            self.assertEqual(handle.read(), PDF)


@skipUnlessDBFeature("has_select_for_update_nowait", "has_select_for_no_key_update")
class ConcurrentUploadTests(PrivateMediaMixin, TransactionTestCase):
    serialized_rollback = True

    def test_first_team_upload_serializes_a_competing_upload(self):
        team = team_services.register_team(Season.current(), registration())
        doc_type = DocumentType.objects.create(name="Team form", applies_to=DocumentType.AppliesTo.TEAM)
        team_locked = Future()

        def upload_second():
            try:
                # Verify the first upload holds the stable row lock without relying on sleeps.
                try:
                    with transaction.atomic():
                        Team.objects.select_for_update(nowait=True, no_key=True).get(pk=team.pk)
                except DatabaseError:
                    team_locked.set_result(True)
                else:
                    team_locked.set_result(False)
                return services.store(team, doc_type, None, pdf("second.pdf"))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                first = services.store(team, doc_type, None, pdf("first.pdf"))
                second_upload = pool.submit(upload_second)
                self.assertTrue(team_locked.result(timeout=5))
            second = second_upload.result(timeout=5)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_current)
        self.assertTrue(second.is_current)
