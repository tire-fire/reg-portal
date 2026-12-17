from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Document, DocumentRequirement


@receiver(post_delete, sender=Document)
def delete_document_file(sender, instance, **kwargs):
    """Remove the file from disk with its row (e.g. when a member or team is deleted)."""
    if instance.file:
        instance.file.delete(save=False)


@receiver(post_delete, sender=DocumentRequirement)
def delete_template_file(sender, instance, **kwargs):
    """Remove a blank form with its request, unless another request uses the same file
    (the move to per-competition requests gave each region's Regionals the old shared form)."""
    if instance.template and not DocumentRequirement.objects.filter(template=instance.template.name).exists():
        instance.template.delete(save=False)
