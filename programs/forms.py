from decimal import Decimal

from django import forms

from accounts.forms import BootstrapFormMixin

from .models import SAFE_HARBOR_WARNING, AssetType, Currency, Program, ScopeAsset, Severity
from .money import MAX_AMOUNT, from_minor, to_minor


class ProgramFormMixin(BootstrapFormMixin):
    """Bootstrap styling, with form-select on drop-down lists."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs["class"] = field.widget.attrs["class"].replace(
                    "form-control", "form-select"
                )


def _textarea(rows=5):
    return forms.Textarea(attrs={"rows": rows})


class ProgramDetailsForm(ProgramFormMixin, forms.ModelForm):
    """Used to create a program and to edit its details. Status, slug,
    organization and publication fields are not fields here."""

    class Meta:
        model = Program
        fields = ("title", "summary", "description")
        widgets = {"summary": _textarea(2), "description": _textarea(8)}
        help_texts = {
            "title": "Up to 120 characters. The program's address is made from it.",
            "summary": "One or two sentences shown in the program list. Up to 300 characters.",
            "description": "What the program covers. Plain text; line breaks are kept.",
        }


class ProgramRulesForm(ProgramFormMixin, forms.ModelForm):
    class Meta:
        model = Program
        fields = ("exclusions", "testing_rules", "disclosure_policy", "eligibility", "safe_harbor")
        widgets = {field: _textarea(6) for field in fields}
        help_texts = {
            "exclusions": ("Required before publishing. Vulnerability types and findings you do not accept."),
            "testing_rules": "Required before publishing. How researchers may and may not test.",
            "disclosure_policy": (
                "Required before publishing. Pre-filled with the coordinated disclosure template."
            ),
            "eligibility": "Optional. Who may take part and receive rewards.",
            "safe_harbor": f"Optional. {SAFE_HARBOR_WARNING}",
        }


class ScopeAssetForm(ProgramFormMixin, forms.ModelForm):
    class Meta:
        model = ScopeAsset
        fields = ("asset_type", "identifier", "in_scope", "notes")
        widgets = {"notes": _textarea(2)}
        labels = {"in_scope": "In scope", "asset_type": "Type"}
        help_texts = {"notes": "Optional, such as 'staging only'. Up to 1,000 characters."}

    def __init__(self, *args, locked=False, **kwargs):
        super().__init__(*args, **kwargs)
        if locked:
            # Once a report uses the asset (Stage 4), its type and identifier are fixed (D4).
            for name in ("asset_type", "identifier"):
                self.fields[name].disabled = True
                self.fields[name].help_text = "Locked: a report uses this asset."


def _amount_field(label):
    return forms.DecimalField(
        label=label,
        required=False,
        min_value=Decimal(0),
        max_value=MAX_AMOUNT,
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0", "inputmode": "decimal"}),
    )


class RewardsForm(ProgramFormMixin, forms.Form):
    """Currency, terms and four optional tiers (decision 6). Amounts are entered
    as decimals and stored as whole hundredths (D6)."""

    reward_currency = forms.ChoiceField(label="Currency", choices=Currency.choices)
    reward_terms = forms.CharField(
        label="Reward terms",
        required=False,
        max_length=10_000,
        widget=_textarea(4),
        help_text="Optional. Conditions for rewards. Reward amounts are records only; no money moves.",
    )
    # One minimum and maximum per severity, declared below the class.

    def __init__(self, *args, program=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.severities = [
            (value, label, self[f"{value}_min"], self[f"{value}_max"]) for value, label in Severity.choices
        ]
        if program is not None and not self.is_bound:
            self.initial["reward_currency"] = program.reward_currency
            self.initial["reward_terms"] = program.reward_terms
            for tier in program.reward_tiers.all():
                self.initial[f"{tier.severity}_min"] = from_minor(tier.min_amount_minor, tier.currency)
                self.initial[f"{tier.severity}_max"] = from_minor(tier.max_amount_minor, tier.currency)

    def clean(self):
        cleaned = super().clean()
        currency = cleaned.get("reward_currency")
        tiers = {}
        for value, _, _, _ in self.severities:
            names = (f"{value}_min", f"{value}_max")
            if any(name in self.errors for name in names):
                continue
            low, high = (cleaned.get(name) for name in names)
            if low is None and high is None:
                continue  # no tier for this severity
            if low is None or high is None:
                self.add_error(names[0], "Enter both a minimum and a maximum, or leave both empty.")
                continue
            if currency is None:
                continue
            converted = []
            for name, amount in zip(names, (low, high), strict=True):
                try:
                    converted.append(to_minor(amount, currency))
                except forms.ValidationError as error:
                    self.add_error(name, error)
            if len(converted) != 2:
                continue
            if converted[0] > converted[1]:
                self.add_error(names[0], "The minimum cannot be more than the maximum.")
                continue
            tiers[value] = tuple(converted)
        cleaned["tiers"] = tiers
        return cleaned


for _value, _label in Severity.choices:
    RewardsForm.base_fields[f"{_value}_min"] = _amount_field(f"{_label} minimum")
    RewardsForm.base_fields[f"{_value}_max"] = _amount_field(f"{_label} maximum")


class DirectoryFilterForm(ProgramFormMixin, forms.Form):
    """Search and filters for the public program directory (FR-PROG-06).

    Reward amounts are compared in the program's own currency, so a minimum
    reward needs a currency: 500 USD and 500 XAF are very different amounts.
    """

    q = forms.CharField(label="Search", required=False, max_length=100)
    asset_type = forms.ChoiceField(
        label="In-scope asset type", required=False, choices=[("", "Any type"), *AssetType.choices]
    )
    rewards = forms.ChoiceField(
        label="Rewards",
        required=False,
        choices=[("", "Any"), ("yes", "With reward ranges"), ("no", "No reward ranges")],
    )
    currency = forms.ChoiceField(
        label="Currency", required=False, choices=[("", "Any currency"), *Currency.choices]
    )
    min_reward = forms.DecimalField(
        label="Top reward at least",
        required=False,
        min_value=Decimal(0),
        max_value=MAX_AMOUNT,
        max_digits=12,
        decimal_places=2,
    )

    def clean(self):
        cleaned = super().clean()
        cleaned["q"] = (cleaned.get("q") or "").strip()
        amount, currency = cleaned.get("min_reward"), cleaned.get("currency")
        cleaned["min_reward_minor"] = None
        if amount is not None:
            if not currency:
                self.add_error("currency", "Choose a currency to compare reward amounts.")
            else:
                try:
                    cleaned["min_reward_minor"] = to_minor(amount, currency)
                except forms.ValidationError as error:
                    self.add_error("min_reward", error)
        return cleaned
