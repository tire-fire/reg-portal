from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Document, DocumentType, PendingFileDeletion


@receiver(post_delete, sender=Document)
def delete_document_file(sender, instance, using, **kwargs):
    PendingFileDeletion.schedule(instance.file, using)


@receiver(post_delete, sender=DocumentType)
def delete_template_file(sender, instance, using, **kwargs):
    PendingFileDeletion.schedule(instance.template, using)
