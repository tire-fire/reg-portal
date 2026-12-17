"""System email: verification, invitations, notifications.

Bodies are plain-text templates in templates/emails/. Staff correspondence
mailboxes (IMAP/SMTP per mailbox) arrive in Phase 2 and don't go through here.
"""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)


def absolute_url(path):
    from core.models import site_url

    return f"{site_url()}{path}"


def send_system_email(to, subject, template, context):
    recipients = [to] if isinstance(to, str) else list(to)
    from core.models import site_url

    context = {"site_name": settings.SITE_NAME, "site_url": site_url(), **context}
    body = render_to_string(f"emails/{template}.txt", context)
    sent = send_mail(
        subject=f"[{settings.SITE_NAME}] {subject}",
        message=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=recipients,
    )
    logger.info("System email %r to %s (sent=%s)", template, recipients, sent)
    return sent
