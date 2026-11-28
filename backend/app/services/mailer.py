"""Outbound transactional email (password reset, invitations).

Uses SMTP (works with SES, SendGrid, Postmark, Mailgun SMTP relays). Without
SMTP_HOST configured, messages are written to the log in development/test only;
in production they are dropped with an error log so secrets never hit logs.
"""
from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Optional

from app.core.config import settings

logger = logging.getLogger(__name__)


class MailNotConfigured(RuntimeError):
    pass


def is_configured() -> bool:
    return bool(settings.SMTP_HOST)


def _send_sync(message: EmailMessage) -> None:
    context = ssl.create_default_context()
    if settings.SMTP_PORT == 465:
        with smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, context=context, timeout=15) as smtp:
            if settings.SMTP_USERNAME:
                smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            smtp.send_message(message)
        return
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
        if settings.SMTP_USE_TLS:
            smtp.starttls(context=context)
        if settings.SMTP_USERNAME:
            smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        smtp.send_message(message)


async def send_email(*, to: str, subject: str, text: str, html: Optional[str] = None) -> bool:
    """Send an email; returns True when handed to the SMTP server (or logged in dev)."""
    if not is_configured():
        if settings.is_production_like:
            logger.error("mail_not_configured subject=%r — set SMTP_HOST to send transactional email", subject)
            return False
        logger.warning("DEV EMAIL (not sent) to=%s subject=%s\n%s", to, subject, text)
        return True

    message = EmailMessage()
    message["From"] = settings.EMAIL_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")
    try:
        await asyncio.to_thread(_send_sync, message)
        return True
    except Exception as exc:
        logger.error("mail_send_failed subject=%r error=%s", subject, type(exc).__name__)
        return False


def password_reset_email(link: str) -> tuple[str, str]:
    subject = "LexFlow — איפוס סיסמה / Password reset"
    text = (
        "קיבלנו בקשה לאפס את הסיסמה לחשבון LexFlow שלך.\n"
        f"לאיפוס הסיסמה: {link}\n"
        f"הקישור תקף ל-{settings.PASSWORD_RESET_TOKEN_MINUTES} דקות. אם לא ביקשת איפוס, אפשר להתעלם מהודעה זו.\n\n"
        "We received a request to reset your LexFlow password.\n"
        f"Reset it here: {link}\n"
        f"The link is valid for {settings.PASSWORD_RESET_TOKEN_MINUTES} minutes. If you did not request this, ignore this email.\n"
    )
    return subject, text


def invitation_email(link: str, organization_name: str, inviter_name: str) -> tuple[str, str]:
    subject = f"LexFlow — הוזמנת להצטרף ל-{organization_name} / You're invited"
    text = (
        f"{inviter_name} הזמין/ה אותך להצטרף ל-{organization_name} ב-LexFlow.\n"
        f"להצטרפות: {link}\n"
        f"הקישור תקף ל-{settings.INVITE_TOKEN_DAYS} ימים.\n\n"
        f"{inviter_name} invited you to join {organization_name} on LexFlow.\n"
        f"Accept the invitation: {link}\n"
        f"The link is valid for {settings.INVITE_TOKEN_DAYS} days.\n"
    )
    return subject, text
