from django.core.management.base import BaseCommand, CommandError

from documents.models import PendingFileDeletion


class Command(BaseCommand):
    help = "Retry committed deletions of private documents, templates and submissions."

    def handle(self, **options):
        failed = 0
        for pending in PendingFileDeletion.objects.all():
            try:
                pending.remove_file()
            except OSError as exc:
                self.stderr.write(f"File cleanup failed: {exc.strerror or exc}")
                failed += 1
        if failed:
            raise CommandError(f"{failed} file deletion(s) failed. Restore storage access and retry.")
