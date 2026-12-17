"""The curated recognition catalogue (feature F27, owner decision D11).

Recognition celebrates learning, quality, responsible conduct and steady
progress. It is never based on report volume, severity, bounty value, speed
or rank, and nothing here is counted or compared between researchers.

Entries are reviewed in code. To retire one, set `retired_on`: nobody can be
awarded it afterwards, and anyone awarded it on or before that date keeps it
(the same rule as retired milestones, condition C3). Never delete or rename a
key that has been awarded.
"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Recognition:
    key: str
    title: str
    description: str
    # Organisation owners may nominate for it; administrators always award.
    nominable: bool = True
    retired_on: date | None = None

    def is_open(self, on=None):
        on = on or date.today()
        return self.retired_on is None or on <= self.retired_on


RECOGNITIONS = (
    Recognition(
        "clear-communicator",
        "Clear communicator",
        "Wrote reports that were easy to understand and act on: clear steps, minimal evidence and an "
        "honest account of impact.",
    ),
    Recognition(
        "scope-steward",
        "Scope steward",
        "Stayed carefully within a program's scope and rules, and asked before testing anything unclear.",
    ),
    Recognition(
        "constructive-collaborator",
        "Constructive collaborator",
        "Answered questions during triage patiently and helped the organisation reproduce and fix an issue.",
    ),
    Recognition(
        "responsible-discloser",
        "Responsible discloser",
        "Kept findings confidential and followed coordinated disclosure from report to fix.",
    ),
    Recognition(
        "steady-learner",
        "Steady learner",
        "Kept learning and improving the quality of their work over time.",
        nominable=False,
    ),
)

BY_KEY = {item.key: item for item in RECOGNITIONS}


def get(key):
    return BY_KEY.get(key)


def open_choices(nominable_only=False, on=None):
    return [
        (item.key, item.title)
        for item in RECOGNITIONS
        if item.is_open(on) and (item.nominable or not nominable_only)
    ]
