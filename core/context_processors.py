from django.conf import settings

from accounts.roles import Role, has_role, is_staff_member


def portal(request):
    user = getattr(request, "user", None)
    return {
        "portal_name": settings.SITE_NAME,
        "site_logo": settings.SITE_LOGO,
        "is_staff_member": is_staff_member(user),
        "is_viewer": has_role(user, Role.VIEWER),
    }
