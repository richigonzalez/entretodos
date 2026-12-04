"""Outgoing email settings, read from the environment.

Two ways to turn on real email:

* ``RESEND_API_KEY``: what the Resend integration on the Vercel Marketplace adds to the
  project. EntreTodos then sends through Resend's SMTP relay.
* ``EMAIL_HOST`` (+ ``EMAIL_HOST_USER`` / ``EMAIL_HOST_PASSWORD``): any other SMTP server.

With neither, emails are printed to the log instead of sent.
"""

from __future__ import annotations

from collections.abc import Mapping

RESEND_SMTP_HOST = "smtp.resend.com"
RESEND_SMTP_USER = "resend"
CONSOLE_BACKEND = "django.core.mail.backends.console.EmailBackend"
SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"


def email_settings(environ: Mapping[str, str]) -> dict[str, object]:
    resend_key = environ.get("RESEND_API_KEY", "")
    host = environ.get("EMAIL_HOST", "") or (RESEND_SMTP_HOST if resend_key else "")
    if not host:
        return {"EMAIL_BACKEND": CONSOLE_BACKEND}
    using_resend = host == RESEND_SMTP_HOST
    return {
        "EMAIL_BACKEND": SMTP_BACKEND,
        "EMAIL_HOST": host,
        "EMAIL_PORT": int(environ.get("EMAIL_PORT", "587")),
        "EMAIL_HOST_USER": environ.get("EMAIL_HOST_USER", "") or (RESEND_SMTP_USER if using_resend else ""),
        "EMAIL_HOST_PASSWORD": environ.get("EMAIL_HOST_PASSWORD", "") or (resend_key if using_resend else ""),
        "EMAIL_USE_TLS": True,
        # Notices go out after a payment is saved; never let a slow mail server hold a request.
        "EMAIL_TIMEOUT": 10,
    }
