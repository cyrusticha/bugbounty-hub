from django import forms

from accounts.forms import BootstrapFormMixin

from .models import DUPLICATE_NAME, Organization, organization_name_key


class OrganizationForm(BootstrapFormMixin, forms.ModelForm):
    """Name, description and website only. Slug, owner and suspension can never
    be set from a form: they are not fields here."""

    # Declared so a typed address without a scheme becomes https://, not http://.
    website = forms.URLField(
        required=False,
        max_length=200,
        assume_scheme="https",
        help_text="Optional. Must start with http:// or https://.",
        widget=forms.URLInput(attrs={"autocomplete": "url"}),
    )

    class Meta:
        model = Organization
        fields = ("name", "description", "website")
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "organization"}),
            "description": forms.Textarea(attrs={"rows": 5}),
        }
        help_texts = {
            "name": "Up to 120 characters. Must be unique.",
            "description": "What your organization does. Up to 2,000 characters, plain text.",
        }

    def clean_name(self):
        """Report a taken name next to the name field. The database constraint on
        name_key is the real guard; this only gives a friendlier message."""
        name = self.cleaned_data["name"]
        others = Organization.objects.filter(name_key=organization_name_key(name))
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        if others.exists():
            raise forms.ValidationError(DUPLICATE_NAME)
        return name
