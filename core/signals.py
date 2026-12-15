from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Region, RegionSchedule, Season


@receiver(post_save, sender=Season)
def create_region_schedules(sender, instance, created, raw=False, **kwargs):
    """A new season starts with a blank schedule for every region teams can pick."""
    if not created or raw:
        return
    for region in Region.objects.filter(active=True, selectable_at_registration=True):
        RegionSchedule.objects.get_or_create(season=instance, region=region)
