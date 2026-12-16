from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Submission


@receiver(post_delete, sender=Submission)
def delete_submission_file(sender, instance, **kwargs):
    """Remove the file with its row (e.g. when a team is deleted)."""
    if instance.file:
        instance.file.delete(save=False)
