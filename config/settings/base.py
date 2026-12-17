"""
Settings shared by every environment.

Environment-specific values (secret key, debug flag, allowed hosts) come from
the .env file in the project root, which Git ignores. See .env.example.
"""

import os
from datetime import timedelta
from pathlib import Path

from csp.constants import NONCE, NONE, SELF
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent

load_dotenv(BASE_DIR / ".env")


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured(f"The {name} environment variable is not set. See .env.example.")
    return value


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


SECRET_KEY = env("DJANGO_SECRET_KEY", required=True)
DEBUG = False
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS")

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "csp",
    "axes",
    "core",
    "audit",
    "accounts",
    "organizations",
    "programs",
    "reports",
    "dashboards",
    "platform_admin",
    "journey",
    "feedback",
    "showcase",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "csp.middleware.CSPMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # Ends the session of a suspended/deactivated account on its next request.
    # Needs the session, authentication and messages middleware above it.
    "accounts.middleware.ActiveAccountMiddleware",
    # After an administrator sets a temporary password, only the password
    # change page and sign-out work until the user picks a new password.
    "accounts.middleware.PasswordChangeRequiredMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # django-axes must be last: it turns a flagged sign-in request into the lockout page.
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "csp.context_processors.nonce",
                "core.context_processors.navigation",
                "journey.context_processors.journey",
                "feedback.context_processors.feedback",
                "showcase.context_processors.showcase",
            ],
        },
    },
]

# ---------------------------------------------------------------------------
# Database: SQLite on the laptop.
# IMMEDIATE transactions take SQLite's write lock at the start of each atomic
# block, so concurrent writers queue (up to 20 seconds) instead of failing.
# ATOMIC_REQUESTS stays off, as Django advises for IMMEDIATE mode.
# ---------------------------------------------------------------------------

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / env("SQLITE_FILENAME", "db.sqlite3"),
        "ATOMIC_REQUESTS": False,
        "OPTIONS": {
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = "accounts.User"

# django-axes checks for a lockout first; ModelBackend then checks the password
# and refuses inactive (suspended) accounts.
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "accounts:profile"
LOGOUT_REDIRECT_URL = "core:home"

# Sessions expire 8 hours after sign-in.
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = False

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Internationalisation and time
# Times are stored in UTC and shown in Africa/Douala.
# ---------------------------------------------------------------------------

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Douala"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static files (Bootstrap is served from here, never from a CDN)
# ---------------------------------------------------------------------------

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# ---------------------------------------------------------------------------
# Security headers and cookies (written out explicitly, not left to defaults)
# ---------------------------------------------------------------------------

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = False

# HTTPS-only settings: off on the laptop (plain HTTP), on in deployment.py.
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

# ---------------------------------------------------------------------------
# Content Security Policy (django-csp 4.0, because Django 5.2 has no built-in CSP)
# Enforced since G5 (Revision 4 Stage 9): report-only from Stage 0 until every
# page was checked. Violations are blocked and reported to /csp-report/, which
# only writes a short line to the "csp" log (Revision 4 Part 7).
# ---------------------------------------------------------------------------

CSP_DIRECTIVES = {
    "default-src": [SELF],
    "script-src": [SELF, NONCE],
    "style-src": [SELF],
    "img-src": [SELF, "data:"],
    "object-src": [NONE],
    "base-uri": [SELF],
    "frame-ancestors": [NONE],
    "form-action": [SELF],
    "report-uri": "/csp-report/",
}

CONTENT_SECURITY_POLICY = {"DIRECTIVES": CSP_DIRECTIVES}
CONTENT_SECURITY_POLICY_REPORT_ONLY = None

# ---------------------------------------------------------------------------
# Registration rate limit (Revision 4 risk list: "registration not throttled").
# At most REGISTRATION_LIMIT new accounts per IP address in REGISTRATION_WINDOW,
# counted from the audit log, so it survives restarts and works with several
# server processes without a cache server.
# ---------------------------------------------------------------------------

REGISTRATION_LIMIT = 5
REGISTRATION_WINDOW = timedelta(hours=1)

# ---------------------------------------------------------------------------
# Sign-in lockout: django-axes 9.1.0 (settings verified against its source)
# 5 failures for the same email + IP pair lock that pair for 15 minutes.
# Only the AccessAttempt table is needed for enforcement; axes' optional
# success and failure logs are off because AuditLog is the single history.
# ---------------------------------------------------------------------------

AXES_ENABLED = True
AXES_HANDLER = "axes.handlers.database.AxesDatabaseHandler"
AXES_FAILURE_LIMIT = 5
AXES_LOCK_OUT_AT_FAILURE = True
AXES_COOLOFF_TIME = timedelta(minutes=15)
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]  # nested list = combined pair
AXES_USERNAME_FORM_FIELD = "username"  # Django's sign-in form posts the email as "username"
AXES_USERNAME_CALLABLE = "accounts.lockout.lockout_username"  # trims and lowercases the email
AXES_CLIENT_IP_CALLABLE = "audit.services.client_ip"  # REMOTE_ADDR only; proxy headers not trusted
AXES_RESET_ON_SUCCESS = True
AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT = True
AXES_LOCKOUT_TEMPLATE = "accounts/locked_out.html"
AXES_DISABLE_ACCESS_LOG = True
AXES_ENABLE_ACCESS_FAILURE_LOG = False
AXES_VERBOSE = False

# ---------------------------------------------------------------------------
# Django admin site: never in base or deployment; development.py enables it.
# ---------------------------------------------------------------------------

ENABLE_DJANGO_ADMIN = False
DJANGO_ADMIN_URL = "dev-admin/"

# Bootstrap alert classes for Django messages ("error" becomes "danger").
MESSAGE_TAGS = {40: "danger"}

# ---------------------------------------------------------------------------
# Logging: console only for now.
# ---------------------------------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}

# ---------------------------------------------------------------------------
# Researcher Journey (owner decisions D1-D7). Private practice cases for
# researchers. Off unless JOURNEY_ENABLED=true is set in the environment:
# when off, every Journey page returns 404 and no Journey link or panel is
# shown anywhere, while stored progress is left untouched.
JOURNEY_ENABLED = env_bool("JOURNEY_ENABLED", default=False)
# Reviewed, version-controlled practice content (never stored in the database).
# JOURNEY_CONTENT_DIR may point elsewhere only to preview content under review.
JOURNEY_CONTENT_DIR = Path(env("JOURNEY_CONTENT_DIR", default=str(BASE_DIR / "journey" / "content")))
# Anti-flood limit on answer checks per user per minute. A security throttle
# only: it is separate from the learning statistic answer_checks, and normal
# practice (unlimited retries at human speed) never reaches it.
JOURNEY_CHECK_LIMIT = 120

# ---------------------------------------------------------------------------
# Phase 2 feedback features (owner decision D8): notification centre, coaching
# reason templates, thank-you notes and "Your report outcomes, explained".
# Off unless FEEDBACK_ENABLED=true; when off, every feedback page returns 404
# and nothing extra is shown. Practice links also need the Journey switched on.
FEEDBACK_ENABLED = env_bool("FEEDBACK_ENABLED", default=False)

# ---------------------------------------------------------------------------
# Phase 3 public showcase and curated recognition (owner decision D11).
# Off unless SHOWCASE_ENABLED=true. Even when on, nothing is public until a
# researcher explicitly publishes their own showcase; when off, every
# showcase and recognition page returns 404 and nothing extra is shown.
SHOWCASE_ENABLED = env_bool("SHOWCASE_ENABLED", default=False)
