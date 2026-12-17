from django import forms

from audit.models import AuditLog
from programs.forms import ProgramFormMixin
from programs.models import ProgramStatus, VulnerabilityCategory
from reports.models import ReportStatus


class SearchForm(ProgramFormMixin, forms.Form):
    q = forms.CharField(label="Search", required=False, max_length=100)


class UserFilterForm(SearchForm):
    state = forms.ChoiceField(
        label="Accounts",
        required=False,
        choices=[("", "All"), ("active", "Active"), ("suspended", "Suspended"), ("admins", "Administrators")],
    )


class ProgramFilterForm(SearchForm):
    status = forms.ChoiceField(required=False, choices=[("", "Any status"), *ProgramStatus.choices])
    suspended = forms.ChoiceField(
        required=False, choices=[("", "Suspended or not"), ("yes", "Suspended only"), ("no", "Not suspended")]
    )


class ReportFilterForm(SearchForm):
    status = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Any status"),
            *[(v, label) for v, label in ReportStatus.choices if v != ReportStatus.DRAFT],
        ],
    )


class AuditFilterForm(ProgramFormMixin, forms.Form):
    actor = forms.CharField(label="Actor email contains", required=False, max_length=254)
    action = forms.ChoiceField(label="Action", required=False)
    date_from = forms.DateField(label="From", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="To", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        actions = AuditLog.objects.order_by("action").values_list("action", flat=True).distinct()
        self.fields["action"].choices = [("", "Any action"), *[(a, a) for a in actions]]


class ReasonForm(ProgramFormMixin, forms.Form):
    reason = forms.CharField(
        label="Reason",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Recorded with the suspension. The audit log keeps only that it happened.",
    )


class CategoryForm(ProgramFormMixin, forms.ModelForm):
    class Meta:
        model = VulnerabilityCategory
        fields = ("name", "group", "cwe_ids", "description", "sort_order")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}
        help_texts = {
            "cwe_ids": "For example CWE-79, CWE-80.",
            "sort_order": "Lower numbers are listed first.",
        }

    def __init__(self, *args, locked=False, **kwargs):
        super().__init__(*args, **kwargs)
        if locked:
            for name in ("name", "group", "cwe_ids"):
                self.fields[name].disabled = True
                self.fields[name].help_text = "Locked: reports use this category."

    def validate_unique(self):
        """Uniqueness of the name is checked by the service (Unicode caseless)."""
