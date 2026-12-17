"""Response-time metrics (FR-METRIC-01, decision 15), calculated from report
records, never stored or hard-coded (FR-DASH-04).

  * Time to first response: submission -> first_response_at, which the workflow
    sets at the organization's first status change or first public message
    (never internal notes, severity changes, the automatic return to Triaging
    or administrator actions).
  * Time to triage: submission -> triaged_at (first Accepted or outcome status).
  * Time to resolution: submission -> resolved_at.
Reports still waiting are left out of the median and average and shown as a
separate count with the age of the oldest.
"""

from dataclasses import dataclass
from datetime import timedelta
from statistics import mean, median

from django.db.models import Count
from django.utils import timezone

from reports.models import Report, ReportStatus

METRICS = (
    ("first_response", "first_response_at", "Time to first response"),
    ("triage", "triaged_at", "Time to triage"),
    ("resolution", "resolved_at", "Time to resolution"),
)


@dataclass
class Metric:
    label: str
    count: int
    median: timedelta | None
    average: timedelta | None


@dataclass
class Waiting:
    count: int
    oldest: timedelta | None


def response_metrics(reports):
    """Median and average for each metric over submitted reports."""
    rows = list(
        reports.exclude(status=ReportStatus.DRAFT).values(
            "submitted_at", "first_response_at", "triaged_at", "resolved_at"
        )
    )
    result = {}
    for key, field, label in METRICS:
        spans = [row[field] - row["submitted_at"] for row in rows if row[field] is not None]
        seconds = [span.total_seconds() for span in spans]
        result[key] = Metric(
            label=label,
            count=len(spans),
            median=timedelta(seconds=median(seconds)) if seconds else None,
            average=timedelta(seconds=mean(seconds)) if seconds else None,
        )
    return result


def waiting_for_response(reports, now=None):
    """Submitted reports with no first response yet, and the oldest one's age."""
    now = now or timezone.now()
    waiting = reports.exclude(status=ReportStatus.DRAFT).filter(first_response_at__isnull=True)
    oldest = waiting.order_by("submitted_at").values_list("submitted_at", flat=True).first()
    return Waiting(count=waiting.count(), oldest=now - oldest if oldest else None)


def count_by(reports, field, choices):
    """(value, label, count) for every member of a TextChoices class, zeros
    included, in choice order."""
    # order_by() clears the model's default ordering, which would otherwise be
    # added to the GROUP BY and split the counts.
    grouped = reports.order_by().values(field).annotate(n=Count("id"))
    counts = {row[field]: row["n"] for row in grouped}
    return [(value, label, counts.get(value, 0)) for value, label in choices.choices]


def median_first_response(program):
    """FR-METRIC-02: shown on the public program page."""
    return response_metrics(Report.objects.filter(program=program))["first_response"].median
