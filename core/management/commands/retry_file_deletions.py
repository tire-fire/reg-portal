from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from documents.models import PendingFileDeletion, PendingTemplateDeletion


class Command(BaseCommand):
    help = "Retry committed deletions of private documents, templates and submissions."

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm-storage-online",
            action="store_true",
            help="Clear missing files only after you verify the correct private storage volume is mounted.",
        )

    def handle(self, confirm_storage_online=False, **options):
        # A rollback can remove the template table before the older queue's
        # migration refuses to drop outstanding file deletions.
        if PendingTemplateDeletion._meta.db_table in connection.introspection.table_names():
            for candidate in PendingTemplateDeletion.objects.all():
                candidate.queue_file()

        failed = 0
        for pending in PendingFileDeletion.objects.all():
            try:
                pending.remove_file(confirm_storage_online=confirm_storage_online)
            except OSError as exc:
                self.stderr.write(f"File cleanup failed: {exc.strerror or exc}")
                failed += 1
        if failed:
            raise CommandError(
                f"{failed} file deletion(s) failed. Restore storage access and retry. "
                "If files are missing, verify the correct volume is mounted before using --confirm-storage-online."
            )
