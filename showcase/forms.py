from django import forms

from .models import RecognitionAward, RecognitionNomination, ShowcaseProfile


class SelectionForm(forms.Form):
    public_name = forms.CharField(
        label="Name to show",
        max_length=60,
        help_text="Shown at the top of your public page. "
        "Use a handle if you prefer not to use your real name.",
    )
    milestones = forms.MultipleChoiceField(
        label="Practice milestones",
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=f"Up to {ShowcaseProfile.MAX_ITEMS}. "
        "Only the title, its description and the month you earned it.",
    )
    recognitions = forms.MultipleChoiceField(
        label="Recognitions",
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=f"Up to {ShowcaseProfile.MAX_ITEMS}. The title, its citation and the month it was awarded.",
    )

    def __init__(self, *args, milestone_choices=(), recognition_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["milestones"].choices = milestone_choices
        self.fields["recognitions"].choices = recognition_choices


class PublishForm(forms.Form):
    consent = forms.BooleanField(
        label="I want this page to be public. I understand anyone with the link can see it, and that I can "
        "unpublish it at any time.",
        error_messages={"required": "Tick the box to confirm you want this page to be public."},
    )


class NominationForm(forms.Form):
    key = forms.ChoiceField(label="Recognition")
    reason = forms.CharField(
        label="Why (private)",
        max_length=RecognitionNomination.MAX_REASON,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Only your organisation and platform administrators see this. It is never shown publicly.",
    )

    def __init__(self, *args, choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["key"].choices = choices


class AwardForm(forms.Form):
    citation = forms.CharField(
        label="Public citation",
        max_length=RecognitionAward.MAX_CITATION,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Shown on the researcher's showcase if they choose to publish it. Describe the conduct in "
        "general terms: no report references, vulnerability details or organisation names.",
    )


class DirectAwardForm(AwardForm):
    email = forms.EmailField(label="Researcher's email address")
    key = forms.ChoiceField(label="Recognition")

    field_order = ("email", "key", "citation")

    def __init__(self, *args, choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["key"].choices = choices
