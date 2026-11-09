from django.db.models.signals import post_migrate
from django.dispatch import receiver

@receiver(post_migrate)
def create_singleton_settings(sender, **kwargs):
    if sender.name == "portal":
        from .models import SiteConfiguration
        SiteConfiguration.objects.get_or_create(pk=1)
