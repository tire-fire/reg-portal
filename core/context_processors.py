from django.conf import settings
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage
from django.utils.functional import SimpleLazyObject

from accounts.roles import Role, has_role, is_staff_member

from .models import Season
from .rules import registration_available


def site_logo_url(request):
    path = settings.SITE_LOGO
    if path and (finders.find(path) if settings.DEBUG else staticfiles_storage.exists(path)):
        return staticfiles_storage.url(path)


def site_favicons(request):
    logo = site_logo_url(request)
    return [{"rel": "icon", "href": logo}] if logo else []


def portal(request):
    user = getattr(request, "user", None)
    return {
        "registration_available": SimpleLazyObject(lambda: registration_available(Season.current())),
        "portal_name": settings.SITE_NAME,
        "site_logo_url": site_logo_url(request),
        "is_staff_member": is_staff_member(user),
        "is_viewer": has_role(user, Role.VIEWER),
    }
