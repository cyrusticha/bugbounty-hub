"""
Settings for a future online deployment over HTTPS.

Not used on the laptop. It exists now so `python manage.py check --deploy`
can verify the security settings from Stage 0 onwards. The database moves to
PostgreSQL when deployment is planned; the SQLite-only transaction_mode option
must not be carried over.
"""

from .base import *  # noqa: F403
from .base import env_list

DEBUG = False
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS")

# The Django admin site is never available in deployment.
ENABLE_DJANGO_ADMIN = False

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

SECURE_SSL_REDIRECT = True
SECURE_PROXY_SSL_HEADER = None
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# Preloading is a long-term commitment for a real domain; decide it at launch.
SECURE_HSTS_PRELOAD = False
