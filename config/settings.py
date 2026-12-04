"""Django settings for EntreTodos.

Configuration comes from environment variables (12-factor). Production runs on Vercel
(serverless Python functions) with Postgres from the Vercel Marketplace (Neon).
"""

from __future__ import annotations

import os
from pathlib import Path

import dj_database_url
from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured

from config.email import email_settings

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


ON_VERCEL = bool(os.environ.get("VERCEL"))
DEBUG = env_bool("DJANGO_DEBUG", default=not ON_VERCEL)

# Where this copy runs: "production" (main), "preview" (develop = staging), or "local".
APP_ENV = os.environ.get("VERCEL_ENV") or os.environ.get("APP_ENV", "local")
IS_PRODUCTION = APP_ENV == "production"
ENV_LABELS = {"production": "Producción", "preview": "Staging", "development": "Desarrollo", "local": "Local"}
ENV_LABEL = ENV_LABELS.get(APP_ENV, APP_ENV)

# Real charges happen only in production. Staging always simulates pey; on a laptop you can opt
# in with PEY_LIVE=1 to try a real key (pey has no sandbox, so that moves real money).
PEY_LIVE = IS_PRODUCTION or (not ON_VERCEL and env_bool("PEY_LIVE"))

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY is required when DEBUG is off.")
    SECRET_KEY = "dev-only-insecure-key-do-not-use-in-production"  # noqa: S105 - local development only
# Old keys still accepted for sessions and signed values while a rotation settles in.
SECRET_KEY_FALLBACKS = env_list("DJANGO_SECRET_KEY_FALLBACKS")

# Fernet keys for pey keys, webhook secrets and phones stored in the database. The first one
# encrypts; every one decrypts. Without it, a key derived from SECRET_KEY is used (see crypto.py).
FIELD_ENCRYPTION_KEYS = env_list("FIELD_ENCRYPTION_KEY") + env_list("FIELD_ENCRYPTION_KEY_FALLBACKS")
for _key in FIELD_ENCRYPTION_KEYS:
    try:
        Fernet(_key)
    except ValueError as exc:
        raise ImproperlyConfigured("FIELD_ENCRYPTION_KEY must be a Fernet key (32 url-safe base64-encoded bytes).") from exc

# Public base URL used in links sent to families (WhatsApp, payment links, webhooks).
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
if not SITE_URL:
    _own_url = os.environ.get("VERCEL_BRANCH_URL") if APP_ENV == "preview" else os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
    SITE_URL = f"https://{_own_url}" if _own_url else ""


def _host(url: str) -> str:
    return url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]


# Only the hosts this deployment is actually served from: its public URL plus the URLs Vercel
# assigns to it (the cron calls one of them).
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS") + [
    host
    for host in (
        _host(SITE_URL),
        os.environ.get("VERCEL_URL", ""),
        os.environ.get("VERCEL_BRANCH_URL", ""),
        os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", ""),
    )
    if host
]
if not ON_VERCEL:
    ALLOWED_HOSTS += ["localhost", "127.0.0.1", "[::1]", "testserver"]

# Same-origin POSTs pass Django's Origin check on their own; this only covers SITE_URL when it
# differs from the host that served the form (for example behind a custom domain).
CSRF_TRUSTED_ORIGINS = [SITE_URL] if SITE_URL.startswith("https://") else []

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "funerals",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "funerals.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "funerals.context.staff_context",
                "funerals.context.environment",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

_database_url = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
if _database_url:
    DATABASES = {
        "default": dj_database_url.parse(
            _database_url,
            conn_max_age=0 if ON_VERCEL else 60,
            conn_health_checks=True,
            ssl_require=ON_VERCEL,
        )
    }
    if ON_VERCEL:
        # Neon's pooled endpoint runs PgBouncer in transaction mode.
        DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
        DATABASES["default"].setdefault("OPTIONS", {})["prepare_threshold"] = None
elif ON_VERCEL:
    # Let the build import settings before a database is attached; every query fails loudly until then.
    DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
else:
    DATABASES = {"default": dj_database_url.parse("postgres://entretodos:entretodos@localhost:5432/entretodos", conn_max_age=60)}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "entretodos_cache",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "home"

LANGUAGE_CODE = "es-mx"
TIME_ZONE = "America/Mexico_City"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
# Serve straight from app static dirs: no collectstatic step needed on serverless builds.
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = DEBUG
WHITENOISE_MAX_AGE = 0 if DEBUG else 3600

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Security
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14
SECURE_HSTS_SECONDS = 0 if DEBUG else 60 * 60 * 24 * 180
SECURE_SSL_REDIRECT = not DEBUG  # Vercel terminates TLS and forwards X-Forwarded-Proto.
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
# *.vercel.app cannot join the HSTS preload list; a custom domain can turn this on later.
SILENCED_SYSTEM_CHECKS = ["security.W021"]
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# Integrations
PEY_BASE_URL = os.environ.get("PEY_BASE_URL", "https://api.pey.mx")
CRON_SECRET = os.environ.get("CRON_SECRET", "")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "EntreTodos <avisos@entretodos.mx>")
globals().update(email_settings(os.environ))
# The demo account logs in with an address on this domain, which receives no mail. Staff
# notices addressed there go to DEMO_INBOX instead, or are skipped when it is empty.
DEMO_EMAIL_DOMAIN = "entretodos.mx"
DEMO_INBOX = os.environ.get("DEMO_INBOX", "")
# Staging sends every email to one inbox, marked in the subject, so testers never mail real people.
EMAIL_REDIRECT_TO = env_list("EMAIL_REDIRECT_TO")
EMAIL_SUBJECT_PREFIX = os.environ.get("EMAIL_SUBJECT_PREFIX", "")
if ON_VERCEL and not IS_PRODUCTION and not EMAIL_REDIRECT_TO:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"  # fail safe: log instead of mailing real people

# Failed sign-ins allowed per account and per address before a short lockout.
LOGIN_MAX_FAILURES = 5
LOGIN_MAX_FAILURES_PER_IP = 20
LOGIN_LOCK_SECONDS = 15 * 60
SIGNUPS_PER_HOUR_PER_IP = 5
# CoDi requests to any phone typed on a public link, per connection.
PUSHES_PER_HOUR_PER_IP = 10
# People outside the family (cooperation link): many share the chapel's wifi or a carrier address.
GUESTS_PER_HOUR_PER_IP = 40
GUESTS_PER_HOUR_PER_SERVICE = 150
GUEST_PUSHES_PER_HOUR_PER_IP = 40
GUEST_PUSHES_PER_PHONE_PER_DAY = 3
PUSH_WINDOW_SECONDS = 60 * 60

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {"django.request": {"level": "WARNING"}},
}
