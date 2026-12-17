from django.utils import timezone

from accounts.tests.helpers import make_user
from organizations.services import create_organization
from programs import services
from programs.models import Program, ScopeAsset


def make_owner(email="owner@example.com", org_name="Acme Security"):
    owner = make_user(email=email, display_name="Owner")
    organization = create_organization(owner, name=org_name, description="We build things.")
    return owner, organization


def make_program(owner, title="Acme Web", **extra):
    values = {"summary": "Find bugs in our web app.", "description": "Our main web application."}
    values.update(extra)
    return services.create_program(owner, title=title, **values)


def make_asset(owner, program, identifier="app.acme.example", **extra):
    values = {"asset_type": "domain", "in_scope": True, "notes": ""}
    values.update(extra)
    return services.add_asset(owner, program, identifier=identifier, **values)


def force_published(program):
    """Publishing arrives in Stage 2b-2; these tests set the stored state directly."""
    Program.objects.filter(pk=program.pk).update(
        status="published",
        published_at=timezone.now(),
        current_revision=1,
        exclusions="Denial of service.",
        testing_rules="No automated scanning.",
    )
    program.refresh_from_db()
    return program


def force_retired(asset):
    """Retiring arrives in Stage 2b-2; this is the same single UPDATE it will run."""
    ScopeAsset.objects.filter(pk=asset.pk).update(is_retired=True, retired_at=timezone.now())
    asset.refresh_from_db()
    return asset


def force_closed(program):
    """Closing through the service needs a published program; tests set it directly."""
    if program.is_draft:
        force_published(program)
    Program.objects.filter(pk=program.pk).update(status="closed")
    program.refresh_from_db()
    return program
