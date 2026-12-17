from django import forms

from .models import COACHING_CHOICES, ThankYouNote


class TemplateForm(forms.Form):
    status = forms.ChoiceField(label="Outcome", choices=COACHING_CHOICES)
    title = forms.CharField(label="Title", max_length=80, help_text="Only your team sees the title.")
    body = forms.CharField(
        label="Text",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text="A starting point: it fills the reason box in triage, where you can edit it before "
        "saving. The researcher sees the reason you save.",
    )


class DeleteTemplateForm(forms.Form):
    confirm = forms.BooleanField(
        label="Delete this template. Reasons already given on reports are not affected.",
        error_messages={"required": "Tick the box to confirm."},
    )


class ThanksForm(forms.Form):
    body = forms.CharField(
        label="Thank-you note (optional)",
        max_length=ThankYouNote.MAX_LENGTH,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Private to the researcher. It is never counted or shown publicly, and it can't be "
        "edited after sending.",
    )


class ReminderForm(forms.Form):
    enabled = forms.BooleanField(
        label="Remind me to practise",
        required=False,
        help_text="Off by default. Reminders appear only in your notifications on this site: no emails.",
    )
    interval_days = forms.TypedChoiceField(
        label="How often, at most",
        coerce=int,
        choices=[],
        widget=forms.RadioSelect,
        help_text="If you practise within this time, no reminder appears. Missing one costs nothing.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import ReminderPreference

        self.fields["interval_days"].choices = ReminderPreference.INTERVALS
