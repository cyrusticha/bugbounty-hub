from accounts.tests.helpers import make_user
from programs import services as program_services
from programs.models import VulnerabilityCategory
from programs.tests.helpers import make_asset, make_owner, make_program
from reports import services


def published_program(owner, title="Acme Web", identifier="app.acme.example"):
    program = make_program(owner, title=title)
    make_asset(owner, program, identifier=identifier)
    program_services.update_rules(owner, program, exclusions="DoS.", testing_rules="No scanners.")
    program.refresh_from_db()
    return program_services.publish(owner, program, expected_status="draft")


def report_data(program, **overrides):
    data = {
        "title": "IDOR on invoices",
        "asset": program.assets.filter(in_scope=True, is_retired=False).order_by("id").first(),
        "affected_location": "https://app.acme.example/invoices/2",
        "category": VulnerabilityCategory.objects.get(name="Broken access control / IDOR"),
        "suggested_severity": "high",
        "summary": "Invoices of other users can be read.",
        "steps_to_reproduce": "1. Sign in.\n2. Change the id.",
        "expected_vs_actual": "Expected 404, got the invoice.",
        "impact": "Data exposure.",
        "proof_of_concept": "GET /invoices/2",
        "remediation": "",
    }
    data.update(overrides)
    return data


def submitted_report(researcher, program, **overrides):
    data = report_data(program, **overrides)
    draft = services.create_draft(researcher, program, data)
    return services.submit(researcher, draft, data, declaration=True)


def move(owner, report, *statuses, **kwargs):
    """Walk a report through statuses as the organization owner."""
    for status in statuses:
        if status == "accepted" and not report.final_severity:
            report = services.set_severity(owner, report, severity="high", reason="Confirmed.")
        report = services.change_status(
            owner, report, new_status=status, expected_status=report.status, **kwargs
        )
    return report


class World:
    """Owner A with a published program, owner B with another, two researchers."""

    def __init__(self):
        self.owner, self.org = make_owner()
        self.other_owner, self.other_org = make_owner(email="other@example.com", org_name="Other Org")
        self.program = published_program(self.owner)
        self.other_program = published_program(
            self.other_owner, title="Other App", identifier="other.example"
        )
        self.alice = make_user(email="alice@example.com", display_name="Alice")
        self.bob = make_user(email="bob@example.com", display_name="Bob")
