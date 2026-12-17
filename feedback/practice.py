"""Links from real outcomes to private practice (F19, F21). A link appears
only when the Practice Journey is switched on and visible to the user."""

from journey import services as journey
from journey.content import get_content


def practice_case(user, key):
    if not key or user is None or not journey.is_visible(user):
        return None
    case = get_content().case(key)
    return case if case is not None and case.status == "published" else None
