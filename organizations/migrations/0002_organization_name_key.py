"""Add name_key: Unicode-aware, case-insensitive organization name uniqueness.

Existing rows get their key from the same function the model uses. If two
existing organizations already clash (for example "ÄCME" and "äcme"), the
migration stops with their IDs instead of guessing which one to rename.
"""

import unicodedata
from collections import defaultdict

from django.db import migrations, models


def organization_name_key(name):
    """Frozen copy of organizations.models.organization_name_key, so this
    migration keeps doing the same thing even if the model's version changes."""
    text = unicodedata.normalize("NFD", (name or "").strip())
    text = unicodedata.normalize("NFKD", text.casefold())
    return unicodedata.normalize("NFKC", text.casefold())


def fill_name_keys(apps, schema_editor):
    Organization = apps.get_model("organizations", "Organization")
    by_key = defaultdict(list)
    for organization in Organization.objects.order_by("pk"):
        organization.name_key = organization_name_key(organization.name)
        organization.save(update_fields=["name_key"])
        by_key[organization.name_key].append(organization.pk)
    clashes = [ids for ids in by_key.values() if len(ids) > 1]
    if clashes:
        raise RuntimeError(
            "Organizations with names that differ only by letter case or accents "
            f"must be renamed before this migration can run. Organization IDs: {clashes}"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="organization",
            name="name_key",
            field=models.TextField(default="", editable=False),
            preserve_default=False,
        ),
        migrations.RunPython(fill_name_keys, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="organization",
            constraint=models.UniqueConstraint(
                fields=("name_key",),
                name="organizations_organization_name_key_unique",
                violation_error_message="An organization with this name already exists.",
            ),
        ),
        migrations.AddConstraint(
            model_name="organization",
            constraint=models.CheckConstraint(
                condition=models.Q(("name_key", ""), _negated=True),
                name="organizations_organization_name_key_not_empty",
            ),
        ),
    ]
