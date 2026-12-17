"""Settings for local development on the laptop (plain HTTP on 127.0.0.1)."""

from .base import *  # noqa: F403
from .base import INSTALLED_APPS, env_bool, env_list

DEBUG = env_bool("DJANGO_DEBUG", default=True)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")

# Django's admin site, for local debugging only, at a non-default address.
# deployment.py never enables it.
ENABLE_DJANGO_ADMIN = True
INSTALLED_APPS = [*INSTALLED_APPS, "django.contrib.admin"]
