from django.core.management.base import BaseCommand

from core.privacy import erase_person, erase_plan


class Command(BaseCommand):
    help = "Erase an email address's personal data (a 'right to delete' request). Shows the plan unless --yes."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--yes", action="store_true", help="Actually erase (can't be undone).")

    def handle(self, email, yes=False, **options):
        plan = erase_plan(email)
        if not plan:
            self.stdout.write(f"Nothing is held about {email}.")
            return
        for line in plan:
            self.stdout.write(f"- {line}")
        if not yes:
            self.stdout.write("Dry run: nothing changed. Run again with --yes to erase.")
            return
        erase_person(email)
        self.stdout.write(self.style.SUCCESS("Erased."))
