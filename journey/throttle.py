"""Anti-flood limit for answer checks (condition C4).

This is a security measure only, kept in Django's cache and never in the
database. It has nothing to do with the learning statistic
JourneyProgress.answer_checks, which never limits anything. A person
practising at human speed never reaches settings.JOURNEY_CHECK_LIMIT checks
in one minute; a script hammering the endpoint does.
"""

import time

from django.conf import settings
from django.core.cache import cache

WINDOW_SECONDS = 60


def _key(user_id, now=None):
    window = int((now if now is not None else time.time()) // WINDOW_SECONDS)
    return f"journey:checks:{user_id}:{window}"


def allow_check(user, now=None):
    """Count one answer check for `user`. False once the per-minute limit is passed."""
    key = _key(user.pk, now)
    if cache.add(key, 1, timeout=WINDOW_SECONDS * 2):
        return True
    try:
        count = cache.incr(key)
    except ValueError:  # expired between add() and incr()
        cache.add(key, 1, timeout=WINDOW_SECONDS * 2)
        return True
    return count <= settings.JOURNEY_CHECK_LIMIT
