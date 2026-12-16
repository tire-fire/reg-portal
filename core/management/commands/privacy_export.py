import json

from django.core.management.base import BaseCommand

from core.privacy import export_person


class Command(BaseCommand):
    help = "Print everything held about an email address as JSON (a 'right to know' request)."

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, email, **options):
        self.stdout.write(json.dumps(export_person(email), indent=2, ensure_ascii=False))
