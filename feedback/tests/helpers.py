from django.conf import settings
from django.core.cache import cache
from django.test import override_settings

from journey.content import clear_cache


class FeedbackMixin:
    """Feedback features switched on (the Journey stays off unless asked)."""

    journey = False

    def setUp(self):
        super().setUp()
        flags = {"FEEDBACK_ENABLED": True}
        if self.journey:
            flags.update(JOURNEY_ENABLED=True, JOURNEY_CONTENT_DIR=settings.BASE_DIR / "journey" / "content")
        self._feedback = override_settings(**flags)
        self._feedback.enable()
        self.addCleanup(self._feedback.disable)
        self.addCleanup(clear_cache)
        clear_cache()
        cache.clear()
