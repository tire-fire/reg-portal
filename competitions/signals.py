from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Competition, Submission


@receiver(post_delete, sender=Submission)
def delete_submission_file(sender, instance, **kwargs):
    """Remove the file with its row (e.g. when a team is deleted)."""
    if instance.file:
        instance.file.delete(save=False)


@receiver(post_delete, sender=Competition)
def unpublish_calendar_entry(sender, instance, **kwargs):
    """A deleted competition's calendar entry stays (with its text) but leaves the public calendar."""
    from core.models import Event

    if instance.calendar_event_id:
        Event.objects.filter(pk=instance.calendar_event_id).update(is_published=False, is_featured=False)
