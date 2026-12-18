import shutil
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature

from competitions.models import Competition, Submission
from core.models import Region, RegionSchedule, Season, TeamState
from teams.models import Team

from .models import Document, DocumentRequirement, DocumentType, PendingFileDeletion
from .tests import PrivateMediaMixin


class FileCleanupTests(PrivateMediaMixin, TestCase):
    def test_stale_document_and_submission_delete_after_team_cascade(self):
        season = Season.current()
        team = Team.objects.create(
            team_id="CLEANUP", school_name="Cleanup School", season=season,
            region=Region.objects.get(code="western"), state=TeamState.objects.get(slug="registered"),
        )
        doc_type = DocumentType.objects.create(name="Release", applies_to=DocumentType.AppliesTo.TEAM)
        competition = Competition.objects.create(name="Practice", season=season)
        slot = competition.slots.create(name="Report")
        document = Document.objects.create(
            team=team, doc_type=doc_type, file="release.pdf", size=6, uploaded_via=Document.Via.TEAM,
        )
        submission = Submission.objects.create(
            team=team, competition=competition, slot=slot, file="report.pdf", size=6, extension="pdf",
        )
        paths = [Path(document.file.path), Path(submission.file.path)]
        for path in paths:
            path.write_bytes(b"upload")

        with self.captureOnCommitCallbacks(execute=True):
            team.delete()
        for path in paths:
            self.assertFalse(path.exists())
        self.assertFalse(PendingFileDeletion.objects.exists())

        with self.captureOnCommitCallbacks(execute=True):
            document.delete()
            submission.delete()
        self.assertFalse(PendingFileDeletion.objects.exists())

    def test_template_delete_uses_live_path_and_does_not_requeue_it(self):
        old_path = Path(self.media, "old.pdf")
        current_path = Path(self.media, "current.pdf")
        for path in (old_path, current_path):
            path.write_bytes(b"upload")
        requirement = DocumentRequirement.objects.create(
            schedule=RegionSchedule.objects.get(season=Season.current(), region__code="western"),
            doc_type=DocumentType.objects.create(name="Release"),
            template=old_path.name,
        )
        DocumentRequirement.objects.filter(pk=requirement.pk).update(template=current_path.name)
        duplicate = DocumentRequirement.objects.get(pk=requirement.pk)

        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            DocumentRequirement.objects.filter(pk=requirement.pk).delete()
            transaction.set_rollback(True)
        self.assertTrue(current_path.exists())
        self.assertFalse(PendingFileDeletion.objects.exists())

        # The first delete has an out-of-date template path; the second still
        # holds the actual path after that file has already been unlinked.
        with self.captureOnCommitCallbacks(execute=True):
            requirement.delete()
        self.assertTrue(old_path.exists())
        self.assertFalse(current_path.exists())
        self.assertFalse(PendingFileDeletion.objects.exists())

        with self.captureOnCommitCallbacks(execute=True):
            duplicate.delete()
        self.assertFalse(PendingFileDeletion.objects.exists())

    def test_queued_callback_after_successful_retry_does_not_unlink_again(self):
        path = Path(self.media, "document.pdf")
        path.write_bytes(b"upload")
        pending = PendingFileDeletion.objects.create(name=path.name)
        call_command("retry_file_deletions")
        self.assertFalse(path.exists())
        pending.remove_file()
        self.assertFalse(PendingFileDeletion.objects.exists())

    def test_wrong_volume_with_expected_directories_keeps_pending_file(self):
        name = "documents/season/team/document.pdf"
        root = Path(self.media)
        path = root / name
        path.parent.mkdir(parents=True)
        path.write_bytes(b"upload")
        PendingFileDeletion.objects.create(name=name)

        with TemporaryDirectory(dir=root.parent) as backup:
            volume = Path(backup, "volume")
            root.rename(volume)
            try:
                path.parent.mkdir(parents=True)
                with self.assertRaisesMessage(CommandError, "--confirm-storage-online"):
                    call_command("retry_file_deletions", stderr=StringIO())
                self.assertTrue(PendingFileDeletion.objects.filter(pk=name).exists())
            finally:
                shutil.rmtree(root)
                volume.rename(root)

        call_command("retry_file_deletions")
        self.assertFalse(path.exists())
        self.assertFalse(PendingFileDeletion.objects.filter(pk=name).exists())

    def test_confirmation_requires_accessible_storage_root(self):
        name = "documents/season/team/document.pdf"
        root = Path(self.media)
        PendingFileDeletion.objects.create(name=name)
        root.rmdir()

        with self.assertRaisesMessage(CommandError, "1 file deletion(s) failed"):
            call_command("retry_file_deletions", "--confirm-storage-online", stderr=StringIO())
        self.assertTrue(PendingFileDeletion.objects.filter(pk=name).exists())

        root.mkdir()
        Path(root, name).parent.mkdir(parents=True)
        call_command("retry_file_deletions", "--confirm-storage-online")
        self.assertFalse(PendingFileDeletion.objects.filter(pk=name).exists())


@skipUnlessDBFeature("has_select_for_update")
class ConcurrentCleanupTests(PrivateMediaMixin, TransactionTestCase):
    serialized_rollback = True

    def test_two_workers_claim_the_same_file(self):
        path = Path(self.media, "document.pdf")
        path.write_bytes(b"upload")
        PendingFileDeletion.objects.create(name=path.name)
        ready = Barrier(2, timeout=5)

        def cleanup():
            try:
                pending = PendingFileDeletion.objects.get(pk=path.name)
                ready.wait()
                pending.remove_file()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            workers = [pool.submit(cleanup) for _ in range(2)]
            for worker in workers:
                worker.result(timeout=10)
        self.assertFalse(path.exists())
        self.assertFalse(PendingFileDeletion.objects.exists())


class FileCleanupMigrationTests(TransactionTestCase):
    serialized_rollback = True

    def test_reversal_refuses_to_drop_queued_paths(self):
        name = "documents/season/team/document.pdf"
        PendingFileDeletion.objects.create(name=name)
        executor = MigrationExecutor(connection)
        previous = [("documents", "0003_current_document_constraints")]
        current = executor.loader.graph.leaf_nodes()

        try:
            with self.assertRaisesMessage(IrreversibleError, "while file deletions are queued"):
                executor.migrate(previous)
            self.assertTrue(PendingFileDeletion.objects.filter(pk=name).exists())

            PendingFileDeletion.objects.filter(pk=name).delete()
            MigrationExecutor(connection).migrate(previous)
            self.assertNotIn(PendingFileDeletion._meta.db_table, connection.introspection.table_names())
        finally:
            MigrationExecutor(connection).migrate(current)
