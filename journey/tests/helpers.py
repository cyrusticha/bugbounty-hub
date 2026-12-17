import json
import shutil
import tempfile
from pathlib import Path

from django.core.cache import cache
from django.test import override_settings

from journey.content import clear_cache, get_content

FIXTURE = Path(__file__).parent / "fixtures" / "content"


class JourneyMixin:
    """Journey switched on, reading the small fixture content."""

    content_dir = FIXTURE

    def setUp(self):
        super().setUp()
        self._journey = override_settings(JOURNEY_ENABLED=True, JOURNEY_CONTENT_DIR=self.content_dir)
        self._journey.enable()
        self.addCleanup(self._journey.disable)
        self.addCleanup(clear_cache)
        clear_cache()
        cache.clear()

    def case(self, key):
        return get_content().case(key)


def copy_fixture():
    """A writable copy of the fixture content; removed after the test."""
    target = Path(tempfile.mkdtemp(prefix="journey-content-"))
    shutil.copytree(FIXTURE, target, dirs_exist_ok=True)
    return target


def edit_json(path, change):
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def answers(case, correct=True):
    return {
        question.id: next(option.id for option in question.options if option.correct is correct)
        for question in case.questions
    }
