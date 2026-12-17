"""Optional practice reminders (feature F25, Phase 3; blueprint Q19).

* Off by default: nothing happens until the user switches reminders on.
* In-app only, inside the existing notification centre. No email or other
  channel: the approved architecture has none.
* At most one reminder at a time, and none while the user has practised
  within their chosen interval. The shortest interval is a week.
* The wording is the same for everyone: it never mentions progress,
  completions, missed days or anything else about the user's activity.
  There are no streaks and nothing is lost by ignoring a reminder.
* The reminder is computed when the notification centre is read, so turning
  reminders off (or hiding the Journey) stops them at once.
"""

from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Max
from django.urls import reverse
from django.utils import timezone

from audit.services import record_event

from . import services
from .models import ReminderPreference

CHANGED = "feedback.reminders_changed"
TEXT = "Practice reminder: a practice case is ready whenever you are."


def can_use(user):
    """Feedback on, and the Practice Journey on and not hidden by the user."""
    if not services.can_use(user):
        return False
    from journey import services as journey

    return journey.is_visible(user)


def preference(user):
    if not user.is_authenticated:
        return None
    if not hasattr(user, "_feedback_reminder"):
        from .notifications import load_markers

        load_markers(user)
    return user._feedback_reminder


def set_preference(user, *, enabled, interval_days, request=None):
    if not can_use(user):
        raise PermissionDenied
    interval_days = int(interval_days)
    if interval_days not in dict(ReminderPreference.INTERVALS):
        raise ValidationError({"interval_days": "Choose one of the listed intervals."})
    current = ReminderPreference.objects.filter(user=user).first()
    if current and current.enabled == enabled and current.interval_days == interval_days:
        return current, False
    now = timezone.now()
    if current is None:
        current = ReminderPreference(user=user, starts_at=now)
    if enabled and not (current.enabled and current.pk):
        current.starts_at = now  # never remind about the time before switching on
    if enabled and current.interval_days != interval_days:
        current.starts_at = now
    current.enabled = enabled
    current.interval_days = interval_days
    current.full_clean()
    current.save()
    user._feedback_reminder = current
    record_event(
        CHANGED,
        actor=user,
        target=current,
        summary="Practice reminders switched on." if enabled else "Practice reminders switched off.",
        request=request,
    )
    return current, True


def _last_practice(user):
    from journey.models import JourneyProgress

    found = JourneyProgress.objects.filter(user=user).aggregate(
        started=Max("started_at"), completed=Max("completed_at")
    )
    times = [value for value in found.values() if value]
    return max(times) if times else None


def due_at(user, now=None):
    """When the current reminder became due, or None if there is none now."""
    pref = preference(user)
    if pref is None or not pref.enabled or not can_use(user):
        return None
    now = now or timezone.now()
    anchor = pref.starts_at
    last = _last_practice(user)
    if last and last > anchor:
        anchor = last
    interval = timedelta(days=pref.interval_days)
    if now < anchor + interval:
        return None
    periods = (now - anchor) // interval
    return anchor + periods * interval


def notification(user, since, now=None):
    """The one reminder to show in the notification centre, or None."""
    when = due_at(user, now)
    if when is None:
        return None
    from .notifications import Notification

    return Notification(when=when, reference="", text=TEXT, url=reverse("journey:home"), is_new=when > since)
