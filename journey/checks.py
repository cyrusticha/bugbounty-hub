"""System check: invalid practice content stops `manage.py check`, runserver
and the test run with a clear list of problems (decision D5)."""

from django.core import checks

from .content import ContentError, clear_cache, get_content, lock_problems


@checks.register()
def journey_content_check(app_configs, **kwargs):
    clear_cache()
    try:
        content = get_content()
    except ContentError as error:
        return [checks.Error(problem, id="journey.E001") for problem in error.problems]
    return [checks.Error(problem, id="journey.E002") for problem in lock_problems(content)]


@checks.register()
def journey_writeups_check(app_configs, **kwargs):
    """The same rules for the Phase 3 write-up challenges (journey.E003/E004)."""
    from . import writeups

    writeups.clear_cache()
    try:
        found = writeups.get_writeups()
    except ContentError as error:
        return [checks.Error(problem, id="journey.E003") for problem in error.problems]
    return [checks.Error(problem, id="journey.E004") for problem in writeups.lock_problems(found)]
