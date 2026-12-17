import unicodedata

from django.conf import settings
from django.core.validators import URLValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

WEBSITE_SCHEMES = ("http", "https")
DUPLICATE_NAME = "An organization with this name already exists."


def organization_name_key(name):
    """The value two names must not share: Unicode caseless matching.

    Follows the Unicode standard's compatibility caseless match (also given in
    Python's unicodedata documentation): normalise, casefold, and repeat, so
    "ÄCME" = "äcme", "Straße" = "STRASSE", full-width "ＡＣＭＥ" = "acme", and
    an accent typed as a separate mark matches the combined letter. The result is
    stored in composed (NFKC) form.
    """
    text = unicodedata.normalize("NFD", (name or "").strip())
    text = unicodedata.normalize("NFKD", text.casefold())
    return unicodedata.normalize("NFKC", text.casefold())


def normalize_website(url):
    """Trim the address and lowercase its scheme (HTTPS://x becomes https://x)."""
    url = (url or "").strip()
    scheme, separator, rest = url.partition("://")
    if separator and scheme.lower() in WEBSITE_SCHEMES:
        return f"{scheme.lower()}://{rest}"
    return url


class Organization(models.Model):
    """A company or team that publishes programs. Never deleted in the MVP.

    Created only through organizations.services.create_organization, which also
    creates the owner membership and the audit entry in one transaction.
    """

    # Shown exactly as the owner typed it (only surrounding spaces removed).
    name = models.CharField(max_length=120)
    # organization_name_key(name), set on every save. Its unique constraint is
    # what enforces "unique regardless of capitalisation" for every alphabet:
    # SQLite's lower() and NOCASE only fold A-Z. TextField because casefolding
    # can make the key longer than the name ("ß" becomes "ss").
    name_key = models.TextField(editable=False)
    # Generated once from the name; never edited, so it is not a form field.
    slug = models.SlugField(max_length=130, unique=True, editable=False)
    description = models.TextField(max_length=2000)
    website = models.URLField(
        max_length=200,
        blank=True,
        validators=[URLValidator(schemes=list(WEBSITE_SCHEMES))],
        help_text="Optional. Must start with http:// or https://.",
    )
    # Set by administrators in Stage 8; no screen and no effect before then.
    is_suspended = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["name_key"],
                name="organizations_organization_name_key_unique",
                violation_error_message=DUPLICATE_NAME,
            ),
            models.CheckConstraint(
                condition=~Q(name_key=""), name="organizations_organization_name_key_not_empty"
            ),
            # Kept as a second guard: it also catches an A-Z-only case change
            # made by a raw database update that skips save().
            models.UniqueConstraint(
                Lower("name"),
                name="organizations_organization_name_ci_unique",
                violation_error_message=DUPLICATE_NAME,
            ),
            models.CheckConstraint(condition=~Q(name=""), name="organizations_organization_name_not_empty"),
            models.CheckConstraint(condition=~Q(slug=""), name="organizations_organization_slug_not_empty"),
            models.CheckConstraint(
                condition=~Q(description=""), name="organizations_organization_description_not_empty"
            ),
            models.CheckConstraint(
                condition=Q(website="")
                | Q(website__startswith="http://")
                | Q(website__startswith="https://"),
                name="organizations_organization_website_http",
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Normalise on every save, not only through forms.
        self.normalize()
        super().save(*args, **kwargs)

    def normalize(self):
        self.name = (self.name or "").strip()
        self.name_key = organization_name_key(self.name)
        self.description = (self.description or "").strip()
        self.website = normalize_website(self.website)

    def clean(self):
        super().clean()
        self.normalize()


class OrganizationMembership(models.Model):
    """Links a user to an organization. MVP: owner memberships only.

    The database guarantees one owner per organization and at most one owned
    organization per user. Allowing several organizations per user later means
    removing the second constraint; permission checks already ask "which
    organizations does this user belong to".
    """

    class Role(models.TextChoices):
        OWNER = "owner", "Owner"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="memberships")
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="memberships")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.OWNER)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "organization"], name="organizations_membership_user_organization_unique"
            ),
            models.UniqueConstraint(
                fields=["organization"],
                condition=Q(role="owner"),
                name="organizations_membership_one_owner_per_organization",
            ),
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(role="owner"),
                name="organizations_membership_one_owned_organization_per_user",
            ),
            models.CheckConstraint(
                condition=Q(role__in=["owner"]), name="organizations_membership_role_valid"
            ),
        ]

    def __str__(self):
        return f"{self.user} ({self.get_role_display()}) in {self.organization}"
