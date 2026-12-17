from decimal import Decimal

from django import forms

from programs.forms import ProgramFormMixin
from programs.models import Severity, VulnerabilityCategory
from programs.money import MAX_AMOUNT, to_minor

from .models import Message, Report, RewardDecision
from .services import allowed_transitions

EVIDENCE_WARNING = (
    "Never paste real passwords, tokens, personal data or harmful payloads. Evidence is text only and is "
    "shown exactly as typed."
)


def _textarea(rows=5):
    return forms.Textarea(attrs={"rows": rows})


class ReportForm(ProgramFormMixin, forms.ModelForm):
    """Draft and submission form (FR-REPORT-02, 03, 08). Every field is optional
    here; the submit service enforces what submission needs."""

    declaration = forms.BooleanField(
        required=False,
        label="I read this program's rules and tested only its in-scope assets, within those rules.",
    )

    class Meta:
        model = Report
        fields = (
            "title",
            "asset",
            "affected_location",
            "category",
            "suggested_severity",
            "summary",
            "steps_to_reproduce",
            "expected_vs_actual",
            "impact",
            "proof_of_concept",
            "remediation",
        )
        labels = {"asset": "Affected in-scope asset", "suggested_severity": "Your suggested severity"}
        widgets = {
            "summary": _textarea(4),
            "steps_to_reproduce": _textarea(6),
            "expected_vs_actual": _textarea(4),
            "impact": _textarea(4),
            "proof_of_concept": _textarea(6),
            "remediation": _textarea(4),
        }
        help_texts = {
            "proof_of_concept": EVIDENCE_WARNING,
            "remediation": "Optional.",
            "suggested_severity": "The organization decides the final severity.",
        }

    def __init__(self, *args, program, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["asset"].queryset = program.assets.filter(in_scope=True, is_retired=False).order_by(
            "created_at", "id"
        )
        self.fields["asset"].empty_label = "Choose an asset"
        self.fields["category"].queryset = VulnerabilityCategory.objects.filter(is_active=True)
        self.fields["category"].empty_label = "Choose a category"
        self.fields["suggested_severity"].choices = [("", "Choose a severity"), *Severity.choices]
        for field in self.fields.values():
            field.required = False

    def content(self):
        data = dict(self.cleaned_data)
        data.pop("declaration", None)
        return data


class StatusForm(ProgramFormMixin, forms.Form):
    new_status = forms.ChoiceField(label="New status")
    reason = forms.CharField(
        label="Reason",
        required=False,
        max_length=2000,
        widget=_textarea(3),
        help_text="Required for Duplicate, Rejected, Out of scope, Not reproducible, Informational "
        "and reopening. "
        "The researcher sees it.",
    )
    duplicate_of = forms.ModelChoiceField(
        label="Original report (for Duplicate)",
        queryset=Report.objects.none(),
        required=False,
        empty_label="Choose the original report",
    )
    expected_status = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, report, **kwargs):
        kwargs.setdefault("auto_id", "status_%s")  # the workspace shows several forms
        super().__init__(*args, **kwargs)
        allowed = allowed_transitions(report.status)
        self.fields["new_status"].choices = [
            (value, label) for value, label in Report.Status.choices if value in allowed
        ]
        originals = Report.objects.submitted().filter(program_id=report.program_id).exclude(pk=report.pk)
        self.fields["duplicate_of"].queryset = originals.order_by("submitted_at")
        self.fields["duplicate_of"].label_from_instance = lambda r: f"{r.reference}: {r.title}"
        self.initial.setdefault("expected_status", report.status)


class SeverityForm(ProgramFormMixin, forms.Form):
    severity = forms.ChoiceField(label="Final severity", choices=Severity.choices)
    reason = forms.CharField(label="Reason", max_length=2000, widget=_textarea(2))

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("auto_id", "severity_%s")  # its "reason" sits next to the status form's
        super().__init__(*args, **kwargs)


class MessageForm(ProgramFormMixin, forms.Form):
    body = forms.CharField(label="Message", max_length=5000, widget=_textarea(4))
    visibility = forms.ChoiceField(
        label="Who can see it",
        choices=Message.Visibility.choices,
        initial=Message.Visibility.PUBLIC,
        help_text="Internal notes are visible only to your organization and platform administrators.",
    )

    def __init__(self, *args, allow_internal=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not allow_internal:
            del self.fields["visibility"]


class QueueFilterForm(ProgramFormMixin, forms.Form):
    program = forms.ModelChoiceField(queryset=None, required=False, empty_label="All programs")
    status = forms.ChoiceField(required=False)
    severity = forms.ChoiceField(label="Final severity", required=False)

    def __init__(self, *args, programs, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["program"].queryset = programs
        statuses = [(v, label) for v, label in Report.Status.choices if v != Report.Status.DRAFT]
        self.fields["status"].choices = [("", "Any status"), ("open", "Open (not finished)"), *statuses]
        self.fields["severity"].choices = [("", "Any severity"), ("none", "Not set yet"), *Severity.choices]


class MyReportsFilterForm(ProgramFormMixin, forms.Form):
    status = forms.ChoiceField(required=False, choices=[("", "Any status"), *Report.Status.choices])


class RewardForm(ProgramFormMixin, forms.Form):
    """FR-REWARD-01. The amount is in the program's currency and stored as whole
    hundredths (D6); XAF whole units only."""

    decision = forms.ChoiceField(label="Reward decision", choices=RewardDecision.Decision.choices)
    amount = forms.DecimalField(
        label="Amount",
        required=False,
        min_value=Decimal("0.01"),
        max_value=MAX_AMOUNT,
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0", "inputmode": "decimal"}),
    )
    note = forms.CharField(label="Note", required=False, max_length=2000, widget=_textarea(2))

    def __init__(self, *args, currency, **kwargs):
        super().__init__(*args, **kwargs)
        self.currency = currency
        self.fields["amount"].label = f"Amount ({currency})"
        self.fields["amount"].help_text = "Required when awarded. A record only; the platform moves no money."

    def clean(self):
        cleaned = super().clean()
        cleaned["amount_minor"] = None
        if cleaned.get("decision") == RewardDecision.Decision.AWARDED:
            amount = cleaned.get("amount")
            if amount is None:
                if "amount" not in self.errors:
                    self.add_error("amount", "Enter the awarded amount.")
            else:
                try:
                    cleaned["amount_minor"] = to_minor(amount, self.currency)
                except forms.ValidationError as error:
                    self.add_error("amount", error)
        return cleaned


class DisputeForm(ProgramFormMixin, forms.Form):
    reason = forms.CharField(
        label="Why do you dispute this outcome?",
        max_length=5000,
        widget=_textarea(5),
        help_text="An administrator reads the full report and both sides' messages, then decides.",
    )


class ResolveDisputeForm(ProgramFormMixin, forms.Form):
    resolution = forms.CharField(label="Outcome", max_length=5000, widget=_textarea(4))
    reopen = forms.BooleanField(
        label="Reopen the report to Triaging",
        required=False,
        help_text="The organization then reviews it again.",
    )
