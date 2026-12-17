from django import template

register = template.Library()


@register.filter
def duration(value):
    """A timedelta as "3 d 4 h", "5 h 10 min" or "12 min"; "—" when empty."""
    if value is None:
        return "—"
    minutes = int(value.total_seconds() // 60)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{max(minutes, 0)} min" if minutes else "under 1 min"
