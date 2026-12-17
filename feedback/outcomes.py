"""Plain explanations of report outcomes, platform starter templates and the
practice case that matches each outcome (owner decisions D8-D10, F19, F21).

This is reviewed product copy kept in code, like the Journey content files.
It explains what an outcome *usually* means; the organization's own reason
on the report always comes first and stays authoritative.
"""

from reports.models import ReportStatus as S

# What each outcome usually means, in plain words. Never a judgement.
EXPLANATIONS = {
    S.NEEDS_INFO: "The team needs more detail before they can decide. Answering their question "
    "returns the report to triage; nothing has been decided against you.",
    S.ACCEPTED: "The team confirmed the issue and accepted it. The final severity is the program's "
    "decision, based on its own severity guidance.",
    S.RESOLVED: "The team reports that the issue is fixed.",
    S.DUPLICATE: "Someone reported the same issue first. This usually says nothing about the quality "
    "of your report: it is a matter of timing.",
    S.REJECTED: "The team decided this isn't a security issue for this program, or that the report "
    "didn't show one. Their reason explains why.",
    S.OUT_OF_SCOPE: "The asset or the type of issue is outside what this program covers. Checking "
    "the scope and exclusion list before testing avoids this.",
    S.NOT_REPRODUCIBLE: "The team followed the report but couldn't make the issue happen. Steps "
    "written for someone with no context are the usual fix.",
    S.INFORMATIONAL: "The team agrees with what you observed, but judged its security impact too "
    "small to act on under this program's criteria.",
    S.CLOSED: "The report is closed. Its history shows the last decision.",
}

# Outcomes shown on "Your report outcomes, explained" (reviewed reports only).
REVIEWED = tuple(EXPLANATIONS)

# The practice case that matches each outcome (chapter/case keys).
PRACTICE_FOR = {
    S.NEEDS_INFO: "report-craft/reproducible-steps",
    S.NOT_REPRODUCIBLE: "report-craft/reproducible-steps",
    S.OUT_OF_SCOPE: "scope/in-or-out",
    S.REJECTED: "report-craft/observed-vs-assumed",
    S.INFORMATIONAL: "impact/same-bug-different-impact",
}
# Accepted with a final severity different from the suggested one.
SEVERITY_PRACTICE = "impact/when-the-program-disagrees"

# Platform starter templates: editable starting points, copied by owners.
STARTERS = [
    (
        "needs-info-steps",
        S.NEEDS_INFO,
        "Need clearer steps",
        "Thank you for the report. We couldn't follow every step yet. Please add the exact "
        "starting state (account type, page), each action in order, and what you saw after "
        "each one.",
    ),
    (
        "not-reproducible",
        S.NOT_REPRODUCIBLE,
        "Couldn't reproduce",
        "Thank you for the report. We followed the steps but couldn't reproduce the behaviour. "
        "If you can still see it, please reply with the exact request and response, and the "
        "time you tested.",
    ),
    (
        "out-of-scope-asset",
        S.OUT_OF_SCOPE,
        "Asset not in scope",
        "Thank you for the report. This asset isn't listed as in scope for this program, so "
        "we can't accept reports about it. Please check the in-scope list before testing.",
    ),
    (
        "informational-low-impact",
        S.INFORMATIONAL,
        "Low security impact",
        "Thank you for the report. We agree with what you observed, but under our severity "
        "guidance its security impact is too low to act on.",
    ),
    (
        "duplicate-earlier",
        S.DUPLICATE,
        "Reported earlier",
        "Thank you for the report. The same issue was reported earlier and is being handled "
        "under the original report.",
    ),
    (
        "rejected-not-security",
        S.REJECTED,
        "Not a security issue",
        "Thank you for the report. We looked into it and this behaviour is intended, so it "
        "isn't a security issue for this program.",
    ),
]
STARTERS_BY_KEY = {key: (status, title, body) for key, status, title, body in STARTERS}
