from django import forms

from .models import Celebration


class PreferencesForm(forms.Form):
    hidden = forms.BooleanField(
        required=False,
        label="Hide the Practice Journey everywhere",
        help_text="Removes the Journey link, dashboard card and tips. Your progress is kept, "
        "and you can come back from your profile page.",
    )
    celebration = forms.ChoiceField(
        choices=Celebration.choices,
        widget=forms.RadioSelect,
        label="Celebrations",
        help_text="Your device's reduce-motion setting is always respected as well.",
    )


class ResetForm(forms.Form):
    confirm = forms.BooleanField(
        required=True,
        label="I understand that this deletes all my practice progress and the milestones that came from it.",
        error_messages={"required": "Tick the box to confirm."},
    )


class WriteupForm(forms.Form):
    """Six sections of a practice write-up. Never saved: the text only lives
    in this request (condition C4)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .writeups import MAX_SECTION, SECTIONS

        for key, label, help_text in SECTIONS:
            self.fields[key] = forms.CharField(
                label=label,
                help_text=help_text,
                required=False,
                max_length=MAX_SECTION,
                strip=True,
                widget=forms.Textarea(attrs={"rows": 6 if key == "steps" else 3, "spellcheck": "true"}),
            )
