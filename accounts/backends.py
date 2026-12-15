import logging

import requests

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import BaseBackend, ModelBackend
from django.core.exceptions import SuspiciousOperation
from django.utils import timezone
from mozilla_django_oidc.auth import OIDCAuthenticationBackend

from .roles import Role, has_role

logger = logging.getLogger(__name__)
User = get_user_model()


class LocalBackend(ModelBackend):
    """Email + password, for team accounts and the break-glass superuser.

    SSO accounts never authenticate here, so registering a local account can't
    be used to get into a staff identity.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username:
            username = username.strip().lower()
        user = super().authenticate(request, username=username, password=password, **kwargs)
        if user is None or user.is_sso:
            return None
        if user.is_superuser and not settings.BREAK_GLASS_LOGIN:
            return None
        if user.is_local_staff and not settings.LOCAL_STAFF_LOGIN:
            return None
        return user


# Admin portal permissions for roles below Administrator. Region limits are
# applied per team by TeamAdmin, not here.
ROLE_PERMISSIONS = {
    Role.ORGANIZER: {
        "teams.add_team",
        "teams.view_team",
        "teams.change_team",
        "teams.view_teammember",
        "teams.add_teammember",
        "teams.change_teammember",
        "teams.delete_teammember",
        "core.view_regionschedule",
        "core.add_regionschedule",
        "core.change_regionschedule",
        "documents.view_document",
        "documents.change_document",
    },
    Role.VIEWER: {"teams.view_team", "teams.view_teammember", "documents.view_document"},
}


class RolePermissionBackend(BaseBackend):
    """Model permissions from portal roles (which come from SSO groups).

    Administrators get everything. Organizers and Viewers only get team pages.
    """

    def _perms(self, user_obj):
        perms = set()
        for role, granted in ROLE_PERMISSIONS.items():
            if has_role(user_obj, role):
                perms |= granted
        return perms

    def has_perm(self, user_obj, perm, obj=None):
        return has_role(user_obj, Role.ADMINISTRATOR) or perm in self._perms(user_obj)

    def has_module_perms(self, user_obj, app_label):
        if has_role(user_obj, Role.ADMINISTRATOR):
            return True
        return any(perm.startswith(f"{app_label}.") for perm in self._perms(user_obj))


def display_name(claims):
    name = claims.get("name")
    if not name:
        name = " ".join(
            part for part in (claims.get("given_name"), claims.get("family_name")) if part
        )
    return name or claims.get("preferred_username") or ""


def extract_groups(claims):
    groups = claims.get(settings.OIDC_GROUPS_CLAIM) or []
    if isinstance(groups, str):
        groups = [groups]
    return sorted({str(g) for g in groups})


class StaffOIDCBackend(OIDCAuthenticationBackend):
    """Generic OIDC login for staff, keyed on the (issuer, sub) pair."""

    def authenticate(self, request, **kwargs):
        try:
            return super().authenticate(request, **kwargs)
        except requests.RequestException as exc:
            # e.g. a wrong client secret (invalid_client) or the provider being down: send the
            # user to the "staff login failed" page instead of a 500, and log why.
            logger.error("OIDC login failed talking to the provider: %s", exc)
            return None

    def get_userinfo(self, access_token, id_token, payload):
        # Userinfo lacks `iss`, and some providers only put groups in the ID
        # token, so merge both. Userinfo wins on conflicts.
        userinfo = super().get_userinfo(access_token, id_token, payload)
        return {**payload, **userinfo}

    def expected_issuer(self):
        return settings.OIDC_OP_ISSUER or ""

    def verify_claims(self, claims):
        if not claims.get("sub") or not claims.get("email"):
            logger.warning("OIDC login rejected: missing sub or email claim.")
            return False
        expected = self.expected_issuer()
        if expected and claims.get("iss") != expected:
            logger.warning("OIDC login rejected: issuer %r != %r", claims.get("iss"), expected)
            return False
        return True

    def filter_users_by_claims(self, claims):
        issuer = claims.get("iss") or self.expected_issuer()
        return User.objects.filter(oidc_issuer=issuer, oidc_sub=claims["sub"])

    def create_user(self, claims):
        email = claims["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            # A team account already owns this address. Don't merge: an SSO
            # identity must never take over a local account, or vice versa.
            raise SuspiciousOperation(
                f"SSO email {email} already belongs to a portal account."
            )
        user = User(
            email=email,
            auth_source=User.Source.OIDC,
            oidc_issuer=claims.get("iss") or self.expected_issuer(),
            oidc_sub=claims["sub"],
            email_verified_at=timezone.now(),
        )
        user.set_unusable_password()
        return self._sync(user, claims, update_email=False)

    def update_user(self, user, claims):
        return self._sync(user, claims, update_email=True)

    def _sync(self, user, claims, *, update_email):
        if update_email:
            email = claims["email"].strip().lower()
            if email != user.email:
                if User.objects.filter(email=email).exclude(pk=user.pk).exists():
                    logger.warning(
                        "Not changing %s to %s: address belongs to another account.",
                        user.email,
                        email,
                    )
                else:
                    user.email = email
        user.full_name = display_name(claims) or user.full_name
        user.oidc_groups = extract_groups(claims)
        user.oidc_synced_at = timezone.now()
        user.save()
        logger.info("Staff SSO login: %s groups=%s", user.email, user.oidc_groups)
        return user
