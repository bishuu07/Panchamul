"""Email helpers shared by the public website features."""

import logging

from django.conf import settings
from django.core.mail import EmailMessage

from .context_processors import get_company


logger = logging.getLogger(__name__)


def company_inbox():
    """Where website notifications go: Company Info email, else the Gmail account."""

    company = get_company()

    if company.pk and company.email:
        return company.email

    return settings.EMAIL_HOST_USER or None


def send_email(subject, body, to, reply_to=None, attachments=()):
    """Send an email; log failures instead of breaking the request."""

    if not to:
        return False

    try:
        message = EmailMessage(
            subject=subject,
            body=body,
            to=[to] if isinstance(to, str) else list(to),
            reply_to=[reply_to] if reply_to else None,
        )
        for attachment in attachments:
            message.attach(*attachment)
        message.send()
        return True
    except Exception:
        logger.exception("Could not send email: %s", subject)
        return False


def notify_company(subject, body, reply_to=None):
    return send_email(subject, body, company_inbox(), reply_to=reply_to)
