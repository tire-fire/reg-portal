from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from accounts.models import RoleMapping, User
from accounts.staff import create_local_staff, set_password_link


class Command(BaseCommand):
    help = (
        "Create a local staff account (for staff login 'local' or 'both'). "
        "Groups are matched against role mappings, e.g. circus-admins or circus-org-west."
    )

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--name", default="")
        parser.add_argument("--group", action="append", default=[], dest="groups",
                            help="Group to give the account. Repeat for several.")
        parser.add_argument("--no-email", action="store_true",
                            help="Print the set-password link instead of emailing it.")

    def handle(self, email, name, groups, no_email, **options):
        email = email.strip().lower()
        if User.objects.filter(email=email).exists():
            raise CommandError(f"An account for {email} already exists.")
        known = set(RoleMapping.objects.values_list("group_name", flat=True))
        unknown = [g for g in groups if g not in known]
        if unknown:
            raise CommandError(
                f"No role mapping for: {', '.join(unknown)}. Known groups: {', '.join(sorted(known)) or 'none'}."
            )
        user = create_local_staff(email, full_name=name, groups=groups, send_email=not no_email)
        if no_email:
            self.stdout.write(f"Set-password link for {email}:\n{set_password_link(user)}")
        else:
            self.stdout.write(f"Created {email} and emailed a set-password link.")
        if not settings.LOCAL_STAFF_LOGIN:
            self.stderr.write(
                "Note: staff login is 'sso', so this account can't sign in until "
                "[auth] staff_login is 'local' or 'both'."
            )
