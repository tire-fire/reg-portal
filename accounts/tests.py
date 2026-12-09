from django.core.exceptions import SuspiciousOperation
from django.test import TestCase, override_settings

from core.models import Region

from .backends import LocalBackend, StaffOIDCBackend
from .models import RoleMapping, User
from .roles import ALL_REGIONS, Role, has_role, region_scope

OIDC_SETTINGS = dict(
    OIDC_RP_CLIENT_ID="portal",
    OIDC_RP_CLIENT_SECRET="secret",
    OIDC_OP_TOKEN_ENDPOINT="https://idp.test/token",
    OIDC_OP_USER_ENDPOINT="https://idp.test/userinfo",
    OIDC_OP_JWKS_ENDPOINT="https://idp.test/jwks",
    OIDC_OP_ISSUER="https://idp.test/application/o/circus/",
)


def claims(**overrides):
    data = {
        "iss": OIDC_SETTINGS["OIDC_OP_ISSUER"],
        "sub": "abc123",
        "email": "Pat@WCComps.org",
        "name": "Pat Organizer",
        "groups": ["circus-organizers", "unrelated"],
    }
    data.update(overrides)
    return data


@override_settings(**OIDC_SETTINGS)
class StaffOIDCBackendTests(TestCase):
    def setUp(self):
        self.backend = StaffOIDCBackend()

    def login(self, **overrides):
        info = claims(**overrides)
        self.assertTrue(self.backend.verify_claims(info))
        users = self.backend.filter_users_by_claims(info)
        if users:
            return self.backend.update_user(users[0], info)
        return self.backend.create_user(info)

    def test_creates_staff_user_with_groups(self):
        user = self.login()
        self.assertEqual(user.email, "pat@wccomps.org")
        self.assertEqual(user.full_name, "Pat Organizer")
        self.assertTrue(user.is_sso)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.oidc_groups, ["circus-organizers", "unrelated"])
        self.assertTrue(has_role(user, Role.ORGANIZER))
        self.assertTrue(has_role(user, Role.VIEWER))
        self.assertFalse(has_role(user, Role.ADMINISTRATOR))

    def test_matches_on_sub_not_email(self):
        first = self.login()
        second = self.login(email="pat.new@wccomps.org", groups=["circus-admins"])
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.email, "pat.new@wccomps.org")
        refreshed = User.objects.get(pk=first.pk)
        self.assertTrue(has_role(refreshed, Role.ADMINISTRATOR))

    def test_removed_group_loses_role_at_next_login(self):
        self.login()
        user = self.login(groups=[])
        user = User.objects.get(pk=user.pk)
        self.assertFalse(has_role(user, Role.VIEWER))

    def test_rejects_wrong_issuer(self):
        self.assertFalse(self.backend.verify_claims(claims(iss="https://evil.test/")))

    def test_refuses_to_take_over_team_account(self):
        User.objects.create_user(email="pat@wccomps.org", password="x" * 14)
        with self.assertRaises(SuspiciousOperation):
            self.login()

    def test_single_string_group_claim(self):
        user = self.login(groups="circus-admins")
        self.assertEqual(user.oidc_groups, ["circus-admins"])

    def test_sso_user_cannot_use_password_login(self):
        user = self.login()
        user.set_password("some-long-password")
        user.save()
        self.assertIsNone(
            LocalBackend().authenticate(None, username=user.email, password="some-long-password")
        )


class RoleScopeTests(TestCase):
    def user(self, *groups):
        return User(email="s@wccomps.org", auth_source=User.Source.OIDC, oidc_groups=list(groups))

    def test_region_scope_union(self):
        west = Region.objects.get(code="western")
        east = Region.objects.get(code="eastern")
        a = RoleMapping.objects.create(group_name="org-west", role="organizer")
        a.regions.add(west)
        b = RoleMapping.objects.create(group_name="org-east", role="organizer")
        b.regions.add(east)

        user = self.user("org-west")
        self.assertTrue(has_role(user, Role.ORGANIZER, west))
        self.assertFalse(has_role(user, Role.ORGANIZER, east))

        both = self.user("org-west", "org-east")
        self.assertEqual(region_scope(both, Role.ORGANIZER), {west.id, east.id})

        global_too = self.user("org-west", "circus-organizers")
        self.assertIs(region_scope(global_too, Role.ORGANIZER), ALL_REGIONS)

    def test_grader_is_not_viewer(self):
        user = self.user("circus-graders")
        self.assertTrue(has_role(user, Role.GRADER))
        self.assertFalse(has_role(user, Role.VIEWER))

    def test_superuser_is_administrator(self):
        user = User(email="root@wccomps.org", is_superuser=True)
        self.assertTrue(has_role(user, Role.ADMINISTRATOR))
        self.assertFalse(has_role(user, Role.GRADER))
