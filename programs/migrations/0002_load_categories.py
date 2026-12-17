"""Load the 20 vulnerability categories from Revision 4 section 1.9 (decision 16).

Descriptions are left empty (decision D8); administrators manage categories from
Stage 8. Reversing removes only these rows, and only while nothing uses them.
"""

import unicodedata

from django.db import migrations

CATEGORIES = [
    ("Access control", "Broken access control / IDOR", "CWE-639, CWE-284"),
    ("Access control", "Privilege escalation", "CWE-269"),
    ("Authentication", "Authentication bypass", "CWE-287"),
    ("Authentication", "Weak session management", "CWE-384, CWE-613"),
    ("Authentication", "Account takeover via password reset", "CWE-640"),
    ("Injection", "SQL injection", "CWE-89"),
    ("Injection", "OS command injection", "CWE-78"),
    ("Injection", "Cross-site scripting (XSS)", "CWE-79"),
    ("Injection", "Server-side template injection", "CWE-1336"),
    ("Server-side", "Server-side request forgery (SSRF)", "CWE-918"),
    ("Server-side", "XML external entity (XXE)", "CWE-611"),
    ("Server-side", "Insecure deserialization", "CWE-502"),
    ("Server-side", "Path traversal / file inclusion", "CWE-22, CWE-98"),
    ("Client-side", "Cross-site request forgery (CSRF)", "CWE-352"),
    ("Client-side", "Open redirect", "CWE-601"),
    ("Data exposure", "Sensitive data exposure", "CWE-200"),
    ("Data exposure", "Cryptographic weakness", "CWE-327"),
    ("Configuration", "Security misconfiguration", "CWE-16, CWE-1004"),
    ("Logic", "Business logic flaw", "CWE-840"),
    ("Other", "Other (explain in the summary)", ""),
]


def name_key(name):
    """Frozen copy of the caseless key used by the model."""
    text = unicodedata.normalize("NFD", (name or "").strip())
    text = unicodedata.normalize("NFKD", text.casefold())
    return unicodedata.normalize("NFKC", text.casefold())


def load(apps, schema_editor):
    Category = apps.get_model("programs", "VulnerabilityCategory")
    for order, (group, name, cwe_ids) in enumerate(CATEGORIES, start=1):
        Category.objects.create(
            name=name, name_key=name_key(name), group=group, cwe_ids=cwe_ids, sort_order=order * 10
        )


def unload(apps, schema_editor):
    Category = apps.get_model("programs", "VulnerabilityCategory")
    Category.objects.filter(name__in=[name for _, name, _ in CATEGORIES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("programs", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(load, unload),
    ]
