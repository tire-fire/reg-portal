import io
import os
import shutil
import tempfile
import zipfile
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import localize

from accounts.models import RoleMapping
from core.models import AuditEvent, Region, Season, TeamState
from teams import services as team_services
from teams.tests import registration, staff_user, west_organizer

from . import services
from .models import Competition, Submission
from .views import SubmissionForm

PDF = b"%PDF-1.7\n%test\n"


def pdf(name="report.pdf", content=PDF):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def pptx(name="slides.pptx", folder="ppt/"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(f"{folder}presentation.xml", "<p/>")
    return SimpleUploadedFile(name, buffer.getvalue())


class CompetitionTestCase(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        override = override_settings(PRIVATE_MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        from django.utils.functional import empty

        from documents.models import private_storage

        private_storage._wrapped = empty  # re-create the storage at the temporary root
        self.addCleanup(setattr, private_storage, "_wrapped", empty)

        self.season = Season.current()
        self.west = Region.objects.get(code="western")
        self.east = Region.objects.get(code="eastern")
        self.team = team_services.register_team(self.season, registration())
        self.team.state = TeamState.objects.get(slug="registered")
        self.team.save()
        self.captain = self.team.captain.user
        self.competition = Competition.objects.create(
            name="Western Regional", season=self.season, status=Competition.Status.PUBLISHED,
            deadline=timezone.now() + timedelta(days=1),
        )
        self.competition.regions.add(self.west)
        services.add_default_slots(self.competition)
        self.report = self.competition.slots.get(name="Report")
        self.slides = self.competition.slots.get(name="Presentation")

    def submit(self, slot=None, upload=None, actor=None, **kwargs):
        kwargs.setdefault("ai_used", False)
        with self.captureOnCommitCallbacks(execute=True):
            return services.submit(self.competition, self.team, slot or self.report, upload or pdf(),
                                   actor=actor or self.captain, **kwargs)


class EligibilityTests(CompetitionTestCase):
    def test_region_state_and_extra_teams(self):
        self.assertEqual(services.competitions_for_team(self.team), [self.competition])
        self.team.state = TeamState.objects.get(slug="pending")
        self.team.save()
        self.assertEqual(services.competitions_for_team(self.team), [])
        self.team.state = TeamState.objects.get(slug="playing")
        self.team.region = self.east
        self.team.save()
        self.assertEqual(services.competitions_for_team(self.team), [])
        self.competition.extra_teams.add(self.team)
        self.assertEqual(services.competitions_for_team(self.team), [self.competition])

    def test_drafts_are_hidden_from_teams(self):
        self.competition.status = Competition.Status.DRAFT
        self.competition.save()
        self.assertEqual(services.competitions_for_team(self.team), [])
        self.client.force_login(self.captain)
        url = reverse("competitions:team_detail", args=[self.team.team_id, self.competition.pk])
        self.assertEqual(self.client.get(url).status_code, 403)


class SubmitTests(CompetitionTestCase):
    def test_upload_versions_receipt_and_timeline(self):
        first = self.submit()
        second = self.submit(upload=pdf("report-v2.pdf", PDF + b"v2"))
        first.refresh_from_db()
        self.assertFalse(first.is_current)
        self.assertTrue(second.is_current)
        self.assertEqual(Submission.objects.filter(team=self.team).count(), 2)
        self.assertIn("Report received for Western Regional", mail.outbox[-1].subject)
        self.assertIn(second.sha256, mail.outbox[-1].body)
        self.assertTrue(self.team.events.filter(kind="submission.uploaded").exists())
        self.assertEqual([s.name for s in services.missing_required(self.competition, self.team)],
                         ["MSA", "SOW", "Final invoice"])

    def test_out_of_order_completion_preserves_newest_admission(self):
        now = timezone.now()
        newest = self.submit(now=now, upload=pdf("final.pdf"))
        older = self.submit(now=now - timedelta(seconds=1), upload=pdf("draft.pdf"))
        self.assertFalse(older.is_current)
        self.assertEqual(Submission.objects.get(is_current=True), newest)
        tied = self.submit(now=now, upload=pdf("corrected.pdf"))
        self.assertEqual(Submission.objects.get(is_current=True), tied)
        self.assertEqual(list(Submission.objects.all()), [tied, newest, older])

    def test_team_deleted_during_staff_upload_leaves_no_file(self):
        upload = pdf()
        chunks = upload.chunks

        def delete_then_read():
            type(self.team).objects.filter(pk=self.team.pk).delete()
            yield from chunks()

        with patch.object(upload, "chunks", delete_then_read):
            with self.assertRaisesMessage(ValidationError, "team no longer exists"):
                self.submit(upload=upload, actor=west_organizer())
        self.assertFalse(Submission.objects.exists())
        self.assertFalse(os.listdir(self.media))

    def test_content_is_checked_not_just_the_name(self):
        with self.assertRaisesRegex(ValidationError, "real PDF"):
            self.submit(upload=pdf(content=b"not a pdf"))
        with self.assertRaisesRegex(ValidationError, "PDF or PowerPoint"):
            self.submit(self.slides, pdf("slides.docx"))
        with self.assertRaisesRegex(ValidationError, "real PowerPoint"):
            self.submit(self.slides, pptx(folder="word/"))
        self.assertTrue(self.submit(self.slides, pptx()).is_current)
        self.report.max_size_mb = 0
        self.report.save()
        with self.assertRaisesRegex(ValidationError, "too large"):
            self.submit()

    def test_ai_disclosure(self):
        with self.assertRaisesRegex(ValidationError, "AI tools"):
            self.submit(ai_used=None)
        with self.assertRaisesRegex(ValidationError, "Describe"):
            self.submit(ai_used=True, ai_description=" ")
        upload = self.submit(ai_used=True, ai_description="Grammar check")
        self.assertEqual(upload.ai_description, "Grammar check")

    def test_deadline_policies(self):
        self.competition.deadline = timezone.now() - timedelta(minutes=1)
        self.competition.save()
        with self.assertRaises(PermissionDenied):
            self.submit()
        self.competition.late_policy = Competition.LatePolicy.FLAG
        self.competition.save()
        self.assertTrue(self.submit().is_late)
        # Staff can always upload for a team, e.g. a file the team emailed by mistake.
        self.competition.late_policy = Competition.LatePolicy.BLOCK
        self.competition.save()
        staff = self.submit(actor=west_organizer(), ai_used=None)
        self.assertEqual(staff.uploaded_via, Submission.Via.STAFF)
        self.assertTrue(staff.is_late)

    def test_not_open_yet_and_archived(self):
        self.competition.submissions_open_at = timezone.now() + timedelta(hours=1)
        self.competition.save()
        with self.assertRaisesRegex(PermissionDenied, "haven't opened"):
            self.submit()
        self.competition.submissions_open_at = None
        self.competition.status = Competition.Status.ARCHIVED
        self.competition.save()
        with self.assertRaises(PermissionDenied):
            self.submit()

    def test_slot_must_belong_to_the_competition(self):
        other = Competition.objects.create(name="Other", season=self.season, status=Competition.Status.PUBLISHED)
        services.add_default_slots(other)
        with self.assertRaises(ValidationError):
            self.submit(other.slots.first())


class PageTests(CompetitionTestCase):
    def test_team_uploads_through_the_page(self):
        self.client.force_login(self.captain)
        self.assertContains(self.client.get(reverse("teams:dashboard")), "Western Regional")
        url = reverse("competitions:team_detail", args=[self.team.team_id, self.competition.pk])
        self.assertContains(self.client.get(url), "Upload Report")
        data = {"slot": self.report.pk, "file": pdf(), "ai_used": "no"}
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, data, follow=True)
        self.assertContains(response, "Tick the box")
        data = {"slot": self.report.pk, "file": pdf(), "ai_used": "no", "confirm": "on"}
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, data, follow=True)
        self.assertContains(response, "Uploaded Report")
        submission = Submission.objects.get(team=self.team)
        download = self.client.get(reverse("competitions:download", args=[submission.pk]))
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/pdf")
        self.assertIn("attachment", download["Content-Disposition"])

    def test_deleted_team_redirects_to_a_working_page(self):
        self.client.force_login(self.captain)
        url = reverse("competitions:team_detail", args=[self.team.team_id, self.competition.pk])
        validate = services.validate_upload

        def delete_during_upload(upload, slot):
            self.team.delete()
            return validate(upload, slot)

        with patch.object(services, "validate_upload", delete_during_upload):
            response = self.client.post(url, {
                "slot": self.report.pk, "file": pdf(), "ai_used": "no", "confirm": "on",
            }, follow=True)
        self.assertContains(response, "This team no longer exists.")
        self.assertFalse(os.listdir(self.media))

    def test_upload_crossing_deadline_uses_admission_time(self):
        self.client.force_login(self.captain)
        url = reverse("competitions:team_detail", args=[self.team.team_id, self.competition.pk])
        received_at = timezone.now()
        self.competition.deadline = received_at + timedelta(minutes=1)
        self.competition.save(update_fields=["deadline"])
        now = received_at
        is_valid = SubmissionForm.is_valid

        def validate_form(form):
            nonlocal now
            result = is_valid(form)
            now = self.competition.deadline
            return result

        data = {"slot": self.report.pk, "file": pdf(), "ai_used": "no", "confirm": "on"}
        with patch("django.utils.timezone.now", side_effect=lambda: now), \
                patch.object(SubmissionForm, "is_valid", validate_form), \
                self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, data)
        self.assertRedirects(response, url, fetch_redirect_response=False)
        submission = Submission.objects.get(team=self.team)
        self.assertEqual(submission.uploaded_at, received_at)
        self.assertFalse(submission.is_late)
        self.assertIn(f"Received: {localize(timezone.localtime(received_at))}", mail.outbox[-1].body)
        self.assertNotIn("marked late", mail.outbox[-1].body)

    def test_downloads_are_limited_to_the_team_and_its_region(self):
        submission = self.submit()
        url = reverse("competitions:download", args=[submission.pk])
        mapping = RoleMapping.objects.create(group_name="org-east", role="organizer")
        mapping.regions.add(self.east)
        for user, status in (
            (staff_user("east@wccomps.org", "org-east"), 403),
            (staff_user("view@wccomps.org", "circus-viewers"), 403),
            (west_organizer(), 200),
            (staff_user("admin@wccomps.org", "circus-admins"), 200),
        ):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, status, user.email)


class AdminTests(CompetitionTestCase):
    def test_new_competition_gets_default_slots_and_organizer_region(self):
        self.client.force_login(west_organizer())
        response = self.client.post(reverse("admin:competitions_competition_add"), {
            "name": "West practice", "season": self.season.pk, "kind": "practice", "status": "draft",
            "late_policy": "block", "require_ai_disclosure": "on",
            "slots-TOTAL_FORMS": 0, "slots-INITIAL_FORMS": 0,
        })
        self.assertEqual(response.status_code, 302, response.content[:2000])
        created = Competition.objects.get(name="West practice")
        self.assertEqual(list(created.regions.all()), [self.west])
        self.assertEqual(created.slots.count(), 5)

    def test_organizers_only_see_their_regions(self):
        east = Competition.objects.create(name="Eastern Regional", season=self.season)
        east.regions.add(self.east)
        self.client.force_login(west_organizer())
        listing = self.client.get(reverse("admin:competitions_competition_changelist"))
        self.assertContains(listing, "Western Regional")
        self.assertNotContains(listing, "Eastern Regional")
        change = self.client.get(reverse("admin:competitions_competition_change", args=[self.competition.pk]))
        self.assertContains(change, self.team.team_id)  # the overview lists eligible teams

    def test_only_empty_drafts_can_be_deleted_and_used_slots_stay(self):
        admin_user = staff_user("admin@wccomps.org", "circus-admins")
        self.client.force_login(admin_user)
        self.submit()
        delete = reverse("admin:competitions_competition_delete", args=[self.competition.pk])
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)
        draft = Competition.objects.create(name="Draft", season=self.season)
        self.client.post(reverse("admin:competitions_competition_delete", args=[draft.pk]), {"post": "yes"})
        self.assertFalse(Competition.objects.filter(pk=draft.pk).exists())

        form = SlotFormSetHelper(self.competition)
        form.mark_deleted(self.report)
        response = self.client.post(reverse("admin:competitions_competition_change", args=[self.competition.pk]),
                                    form.data)
        self.assertContains(response, "protected related objects")
        self.assertTrue(self.competition.slots.filter(pk=self.report.pk).exists())

    def test_retention_purge_deletes_submissions(self):
        from core.privacy import purge_season

        upload = self.submit()
        path = upload.file.path
        with self.captureOnCommitCallbacks(execute=True):
            purge_season(self.season, dry_run=False)
            self.assertFalse(Submission.objects.exists())
            self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(path))


class SlotFormSetHelper:
    """POST data for the competition change form with its current slots."""

    def __init__(self, competition):
        c = competition
        self.data = {
            "name": c.name, "season": c.season_id, "kind": c.kind, "status": c.status,
            "regions": [r.pk for r in c.regions.all()], "late_policy": c.late_policy,
            "deadline_0": "", "deadline_1": "", "require_ai_disclosure": "on",
        }
        slots = list(c.slots.all())
        self.slots = slots
        self.data.update({"slots-TOTAL_FORMS": len(slots), "slots-INITIAL_FORMS": len(slots)})
        for i, s in enumerate(slots):
            self.data.update({
                f"slots-{i}-id": s.pk, f"slots-{i}-competition": c.pk, f"slots-{i}-name": s.name,
                f"slots-{i}-instructions": s.instructions, f"slots-{i}-file_types": s.file_types,
                f"slots-{i}-max_size_mb": s.max_size_mb, f"slots-{i}-order": s.order,
                **({f"slots-{i}-required": "on"} if s.required else {}),
            })

    def mark_deleted(self, slot):
        self.data[f"slots-{self.slots.index(slot)}-DELETE"] = "on"


class DeleteTeamTests(CompetitionTestCase):
    def test_admin_deletes_a_team_with_submissions(self):
        submission = self.submit()
        path = submission.file.path
        label = str(self.team)
        admin_user = staff_user("admin@wccomps.org", "circus-admins")
        self.client.force_login(admin_user)
        url = reverse("admin:teams_team_delete", args=[self.team.pk])
        self.assertNotContains(self.client.get(url), "doesn't have permission")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"post": "yes"})
            self.assertFalse(Submission.objects.exists())
            self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(path))
        kept = AuditEvent.objects.filter(team_label=label)
        self.assertTrue(kept.filter(kind="submission.uploaded").exists())
        self.assertTrue(kept.filter(kind="team.deleted").exists())

    def test_rolled_back_deletion_keeps_submission_file(self):
        submission = self.submit()
        pk, path = submission.pk, submission.file.path
        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                Submission.objects.filter(pk=pk).delete()
                self.assertFalse(Submission.objects.filter(pk=pk).exists())
                transaction.set_rollback(True)
        self.assertTrue(Submission.objects.filter(pk=pk).exists())
        self.assertTrue(os.path.exists(path))
