from unittest.mock import patch

import jwt
from django.core.exceptions import SuspiciousOperation
from django.db import transaction
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Region

from .backends import LocalBackend, StaffOIDCBackend
from .models import RoleMapping, User
from .roles import ALL_REGIONS, Role, has_role, region_scope

OIDC_SETTINGS = dict(
    OIDC_RP_CLIENT_ID="portal",
    OIDC_RP_CLIENT_SECRET="oidc-test-signing-key-for-hs256-only",
    OIDC_RP_SIGN_ALGO="HS256",
    OIDC_GROUPS_CLAIM="groups",
    OIDC_OP_TOKEN_ENDPOINT="https://idp.test/token",
    OIDC_OP_USER_ENDPOINT="https://idp.test/userinfo",
    OIDC_OP_JWKS_ENDPOINT="https://idp.test/jwks",
    OIDC_OP_ISSUER="https://idp.test/application/o/circus/",
)


def claims(**overrides):
    data = {
        "iss": OIDC_SETTINGS["OIDC_OP_ISSUER"],
        "aud": OIDC_SETTINGS["OIDC_RP_CLIENT_ID"],
        "nonce": "test-nonce",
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

    def login(self, *, userinfo=None, omit=(), **overrides):
        signed = claims(**overrides)
        for name in omit:
            del signed[name]
        token = jwt.encode(signed, self.backend.OIDC_RP_CLIENT_SECRET, algorithm="HS256")
        payload = self.backend.verify_token(token, nonce="test-nonce")
        with patch("mozilla_django_oidc.auth.requests.get") as get:
            get.return_value.headers = {"content-type": "application/json"}
            get.return_value.json.return_value = {"sub": "abc123"} if userinfo is None else userinfo
            return self.backend.get_or_create_user("access-token", token, payload)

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

    def test_rejects_invalid_signed_binding_even_with_matching_userinfo_claims(self):
        userinfo = claims(azp="portal")
        for overrides in (
            {"iss": "https://other.test/"},
            {"omit": ("iss",)},
            {"aud": "another-client"},
            {"omit": ("aud",)},
            {"aud": ["portal", "other"]},
            {"aud": ["portal", "other"], "azp": "other"},
            {"azp": "other"},
            {"omit": ("sub",)},
        ):
            with self.subTest(**overrides), self.assertRaises(SuspiciousOperation):
                self.login(userinfo=userinfo, **overrides)

    def test_userinfo_must_match_signed_subject(self):
        for userinfo in ({}, {"sub": "different-user"}):
            with self.subTest(userinfo=userinfo), self.assertRaises(SuspiciousOperation):
                self.login(userinfo=userinfo)

    def test_signed_groups_win_but_userinfo_can_fill_gaps(self):
        userinfo = claims(iss="https://other.test/", groups=["circus-admins"])
        user = self.login(aud=["portal", "other"], azp="portal", groups=[], userinfo=userinfo)
        self.assertEqual(user.oidc_issuer, OIDC_SETTINGS["OIDC_OP_ISSUER"])
        self.assertFalse(has_role(user, Role.ADMINISTRATOR))
        self.assertTrue(has_role(self.login(omit=("groups",), userinfo=userinfo), Role.ADMINISTRATOR))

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

    def test_role_mapping_prevents_single_and_bulk_region_deletion(self):
        region = Region.objects.create(name="Temporary", code="temporary")
        other = Region.objects.create(name="Other temporary", code="other-temporary")
        mapping = RoleMapping.objects.create(group_name="regional-admins", role=Role.ADMINISTRATOR)
        mapping.regions.add(region)
        for delete in (region.delete, Region.objects.filter(pk__in=[region.pk, other.pk]).delete):
            with self.assertRaises(ProtectedError), transaction.atomic():
                delete()
        self.assertEqual(region_scope(self.user(mapping.group_name), Role.ADMINISTRATOR), {region.pk})
        self.assertTrue(Region.objects.filter(pk=other.pk).exists())

    def test_grader_is_not_viewer(self):
        user = self.user("circus-graders")
        self.assertTrue(has_role(user, Role.GRADER))
        self.assertFalse(has_role(user, Role.VIEWER))

    def test_superuser_is_administrator(self):
        user = User(email="root@wccomps.org", is_superuser=True)
        self.assertTrue(has_role(user, Role.ADMINISTRATOR))
        self.assertFalse(has_role(user, Role.GRADER))


class PortalConfigTests(TestCase):
    def write(self, text):
        import tempfile
        from pathlib import Path

        handle = tempfile.NamedTemporaryFile("w", suffix=".ini", delete=False)
        handle.write(text)
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return handle.name

    def test_reads_sections_by_setting_name(self):
        from registration.config import Config

        config = Config(self.write("[auth]\nstaff_login = local\n[email]\npassword = p%ss\n"))
        self.assertEqual(config.get("STAFF_LOGIN"), "local")
        self.assertEqual(config.get("EMAIL_HOST_PASSWORD"), "p%ss")
        self.assertIsNone(config.get("OIDC_RP_CLIENT_ID"))

    def test_unknown_key_is_an_error(self):
        from registration.config import Config

        with self.assertRaisesMessage(RuntimeError, "[auth] staff_logn"):
            Config(self.write("[auth]\nstaff_logn = local\n"))

    def test_missing_file_is_fine(self):
        from registration.config import Config

        self.assertFalse(Config("/nonexistent/portal.ini").loaded)


class LocalStaffTests(TestCase):
    PASSWORD = "correct-horse-battery-staple"

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        from core.models import Region

        self.west = Region.objects.get(code="western")
        mapping = RoleMapping.objects.create(group_name="circus-org-west", role="organizer")
        mapping.regions.add(self.west)
        self.user = User.objects.create_user(email="lead@wccomps.org", password=self.PASSWORD)
        self.user.staff_groups = ["circus-org-west"]
        self.user.save()

    def login(self):
        return self.client.post(reverse("accounts:login"), {"username": "lead@wccomps.org", "password": self.PASSWORD})

    @override_settings(LOCAL_STAFF_LOGIN=True)
    def test_local_staff_gets_roles_from_groups(self):
        from accounts.roles import Role, has_role

        self.assertTrue(has_role(self.user, Role.ORGANIZER, self.west))
        self.assertFalse(has_role(self.user, Role.ADMINISTRATOR))
        response = self.login()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/admin/").status_code, 200)

    @override_settings(LOCAL_STAFF_LOGIN=False)
    def test_sso_only_refuses_local_staff(self):
        from accounts.roles import Role, has_role

        self.assertFalse(has_role(User.objects.get(pk=self.user.pk), Role.ORGANIZER))
        self.assertEqual(self.login().status_code, 200)  # form redisplayed with an error

    @override_settings(BREAK_GLASS_LOGIN=False)
    def test_break_glass_can_be_disabled(self):
        User.objects.create_superuser(email="root@localhost.test", password=self.PASSWORD)
        response = self.client.post(reverse("accounts:login"),
                                    {"username": "root@localhost.test", "password": self.PASSWORD})
        self.assertEqual(response.status_code, 200)

    @override_settings(LOCAL_STAFF_LOGIN=True)
    def test_admin_creates_staff_and_emails_link(self):
        from django.core import mail

        admin = User.objects.create_superuser(email="root@localhost.test", password=self.PASSWORD)
        self.client.force_login(admin)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("admin:accounts_user_add"), {
                "email": "new@wccomps.org", "full_name": "New Lead", "staff_groups": ["circus-org-west"],
            })
            self.assertFalse(mail.outbox)
        self.assertEqual(response.status_code, 302)
        new = User.objects.get(email="new@wccomps.org")
        self.assertEqual(new.staff_groups, ["circus-org-west"])
        self.assertFalse(new.has_usable_password())
        self.assertIn("/password/reset/", mail.outbox[-1].body)

    def test_rolled_back_staff_creation_sends_no_link(self):
        from django.core import mail

        self.client.force_login(User.objects.create_superuser(email="root@localhost.test"))
        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            response = self.client.post(reverse("admin:accounts_user_add"), {
                "email": "new@wccomps.org", "full_name": "New Lead", "staff_groups": ["circus-org-west"],
            })
            self.assertEqual(response.status_code, 302)
            transaction.set_rollback(True)
        self.assertFalse(mail.outbox)
        self.assertFalse(User.objects.filter(email="new@wccomps.org").exists())

    def test_addstaff_command(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("addstaff", "cmd@wccomps.org", "--group", "circus-org-west", "--no-email", stdout=out, stderr=StringIO())
        self.assertIn("/password/reset/", out.getvalue())
        self.assertEqual(User.objects.get(email="cmd@wccomps.org").staff_groups, ["circus-org-west"])


@override_settings(**OIDC_SETTINGS, OIDC_OP_AUTHORIZATION_ENDPOINT="https://idp.test/authorize")
class OIDCProviderErrorTests(TestCase):
    def test_token_error_shows_failed_page_not_500(self):
        from unittest import mock

        import requests

        backend = StaffOIDCBackend()
        error = requests.HTTPError("Get Token Error (status: 400, body: invalid_client)")
        with mock.patch("mozilla_django_oidc.auth.OIDCAuthenticationBackend.authenticate", side_effect=error), \
                self.assertLogs("accounts.backends", "ERROR") as logs:
            self.assertIsNone(backend.authenticate(None, code="x", state="y"))
        self.assertIn("invalid_client", logs.output[0])
