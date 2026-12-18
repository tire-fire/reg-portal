from django.db import connections
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from .models import Document, DocumentRequirement, PendingFileDeletion, PendingTemplateDeletion


@receiver(pre_delete, sender=Document)
def delete_document_file(sender, instance, using, **kwargs):
    PendingFileDeletion.schedule_for_delete(sender, instance, "file", using)


@receiver(pre_delete, sender=DocumentRequirement)
def capture_template_path(sender, instance, using, **kwargs):
    # Lock only the live requirement, without blocking upload FK checks before
    # the collector's SET_NULL update. The committed candidate handles sharing.
    path = (sender._base_manager.using(using)
            .select_for_update(no_key=connections[using].features.has_select_for_no_key_update)
            .filter(pk=instance.pk).order_by().values_list("template", flat=True).first())
    if path:
        PendingTemplateDeletion.schedule(instance.pk, path, using)
