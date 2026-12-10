from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Document, DocumentType


@receiver(post_delete, sender=Document)
def delete_document_file(sender, instance, **kwargs):
    """Remove the file from disk with its row (e.g. when a member or team is deleted)."""
    if instance.file:
        instance.file.delete(save=False)


@receiver(post_delete, sender=DocumentType)
def delete_template_file(sender, instance, **kwargs):
    if instance.template:
        instance.template.delete(save=False)
