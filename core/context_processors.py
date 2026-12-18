from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.functional import SimpleLazyObject

from accounts.roles import Role, has_role, is_staff_member

from .models import Season
from .rules import registration_available


def site_logo_url(request):
    """Only optional branding may be absent from the release manifest."""
    path = settings.SITE_LOGO
    if not path or (settings.DEBUG and not finders.find(path)):
        return None
    try:
        return static(path)
    except ValueError:
        return None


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
