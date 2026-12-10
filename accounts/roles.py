"""Staff roles computed from groups: IdP groups, or admin-assigned groups for local staff.

Roles are derived on each request from the groups stored at the user's last
SSO login and the current RoleMapping table, so editing a mapping takes effect
immediately and removing someone from a group takes effect at next login.

Each role resolves to a region scope: ALL_REGIONS, or a set of region IDs.
"""

from django.conf import settings
from django.core.exceptions import PermissionDenied

from .models import RoleMapping

Role = RoleMapping.Role
ALL_REGIONS = None

# Higher tiers include lower ones. Grader is deliberately not implied by
# anything, and doesn't imply Viewer, so blind graders can't browse teams.
IMPLIES = {
    Role.ADMINISTRATOR: {Role.ADMINISTRATOR, Role.ORGANIZER, Role.VIEWER},
    Role.ORGANIZER: {Role.ORGANIZER, Role.VIEWER},
    Role.GRADER: {Role.GRADER},
    Role.VIEWER: {Role.VIEWER},
}

_CACHE_ATTR = "_circus_role_scopes"


def _merge(scopes, role, regions):
    if role in scopes and scopes[role] is ALL_REGIONS:
        return
    if regions is ALL_REGIONS:
        scopes[role] = ALL_REGIONS
    else:
        scopes.setdefault(role, set()).update(regions)


def _groups(user):
    """SSO groups for SSO users; admin-assigned groups for local staff, if enabled."""
    if user.is_sso:
        return user.oidc_groups or []
    if settings.LOCAL_STAFF_LOGIN:
        return user.staff_groups or []
    return []


def role_scopes(user):
    """Return {role: ALL_REGIONS | set(region_id)} for a user."""
    if not user or not user.is_authenticated or not user.is_active:
        return {}
    cached = getattr(user, _CACHE_ATTR, None)
    if cached is not None:
        return cached

    scopes = {}
    if user.is_superuser:
        for implied in IMPLIES[Role.ADMINISTRATOR]:
            _merge(scopes, implied, ALL_REGIONS)
    elif _groups(user):
        mappings = RoleMapping.objects.filter(
            group_name__in=_groups(user)
        ).prefetch_related("regions")
        for mapping in mappings:
            region_ids = {r.id for r in mapping.regions.all()} or ALL_REGIONS
            for implied in IMPLIES[mapping.role]:
                _merge(scopes, implied, region_ids)

    setattr(user, _CACHE_ATTR, scopes)
    return scopes


def has_role(user, role, region=None):
    """True if the user has the role, and (if given) it covers the region."""
    scopes = role_scopes(user)
    if role not in scopes:
        return False
    if region is None or scopes[role] is ALL_REGIONS:
        return True
    region_id = getattr(region, "id", region)
    return region_id in scopes[role]


def region_scope(user, role):
    """ALL_REGIONS, a set of region IDs, or an empty set if no such role."""
    return role_scopes(user).get(role, set())


def is_staff_member(user):
    return bool(role_scopes(user))


def require_role(user, role, region=None):
    if not has_role(user, role, region):
        raise PermissionDenied
