from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from .models import Document, DocumentRequirement, PendingFileDeletion


@receiver(post_delete, sender=Document)
def delete_document_file(sender, instance, using, **kwargs):
    PendingFileDeletion.schedule(instance.file, using)


@receiver(pre_delete, sender=DocumentRequirement)
def lock_requirement_for_deletion(sender, instance, using, **kwargs):
    # The collector sets document foreign keys to NULL before deleting this row.
    # Match the upload lock order: requirement first, documents second.
    sender.objects.using(using).select_for_update().filter(pk=instance.pk).exists()


@receiver(post_delete, sender=DocumentRequirement)
def delete_template_file(sender, instance, using, **kwargs):
    """Remove a blank form with its request, unless another request uses the same file
    (the move to region requests gave every region the old shared form)."""
    if instance.template and not DocumentRequirement.objects.using(using).filter(
            template=instance.template.name).exists():
        PendingFileDeletion.schedule(instance.template, using)
