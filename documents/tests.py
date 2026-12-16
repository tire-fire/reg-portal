import shutil
import tempfile
from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import RoleMapping
from core.models import Region, RegionSchedule, Season
from teams import services as team_services
from teams.models import Team, TeamMember
from teams.services import TeamRuleError
from teams.tests import PASSWORD, links_in, path_of, registration, staff_user

from . import services
from .models import Document, DocumentType, private_storage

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
        services.review(resume, Document.Status.REJECTED, note="Use your full name", actor=admin)
        self.assertIn("needs a new upload", mail.outbox[-1].subject)
        self.assertIn("ana@example.edu", mail.outbox[-1].to)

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
        team_services.remove_member(self.ana)
        import os

        self.assertFalse(os.path.exists(path))
