from django.db.models import Subquery
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from .models import Document, DocumentRequirement, PendingFileDeletion


@receiver(pre_delete, sender=Document)
def delete_document_file(sender, instance, using, **kwargs):
    PendingFileDeletion.schedule_for_delete(sender, instance, "file", using)


@receiver(pre_delete, sender=DocumentRequirement)
def capture_template_path(sender, instance, using, **kwargs):
    requirements = sender._base_manager.using(using)
    live_template = requirements.filter(pk=instance.pk).order_by().values("template")[:1]
    # Migrated requirements can share a file. Lock the sharing rows in the same order
    # so concurrent deletions can't each mistake the other's row for a surviving reference.
    sharing = (requirements.filter(template=Subquery(live_template)).exclude(template="")
               .select_for_update().order_by("pk").values_list("pk", "template"))
    instance._deleted_template_path = next((path for pk, path in sharing if pk == instance.pk), None)


@receiver(post_delete, sender=DocumentRequirement)
def delete_template_file(sender, instance, using, **kwargs):
    # The collector deletes all rows of this model before sending post_delete.
    path = instance._deleted_template_path
    if path and not sender._base_manager.using(using).filter(template=path).exists():
        PendingFileDeletion.schedule(path, using)
