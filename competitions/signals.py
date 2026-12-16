from django.db.models.signals import post_delete
from django.dispatch import receiver

from documents.models import PendingFileDeletion

from .models import Submission


@receiver(post_delete, sender=Submission)
def delete_submission_file(sender, instance, using, **kwargs):
    PendingFileDeletion.schedule(instance.file, using)
