# BugBounty Hub: portfolio description

**Project name:** BugBounty Hub
**Category:** Cybersecurity & Software Engineering
**Thumbnail:** `thumbnail.png` (1600 × 1000) or `thumbnail-small.png` (800 × 500)

## Short description (for a project card)

A full-stack bug bounty management platform built with Python and Django.
Organizations publish authorized testing programs, researchers submit
structured vulnerability reports, and organizations triage them through to
a severity and reward decision.

## Description (for a project page)

BugBounty Hub is a locally runnable bug bounty platform that I designed and
built from scratch. Organizations publish security-testing programs with a
defined scope, rules and reward ranges. Researchers browse a public program
marketplace, submit structured vulnerability reports and track each report
through triage. Organization owners review reports in a triage workspace and
set final severity. They can message researchers and record reward decisions.
Administrators manage users, programs and disputes, and review an append-only
audit log.

The project is one Django application with server-rendered pages, three
user roles and a security baseline. It is covered by 714 automated tests.

## The problem it addresses

Vulnerability disclosure works only when researchers know exactly what they
may test and organizations receive reports they can reproduce and act on.
BugBounty Hub brings the whole lifecycle into one place: a published scope,
a structured report form, a tracked triage workflow and recorded outcomes,
with every important action audited.

## Main features

- Program management: scope assets, exclusions, testing rules, disclosure
  policy, reward ranges by severity, publishing checklist and revisions.
- Public program marketplace with search and filters.
- Structured vulnerability reports with CWE-mapped categories, private drafts
  and tracked history.
- Triage workflow: status changes, final severity, duplicate linking, messages
  and internal notes.
- Reward decisions and a dispute process (records only; no payments).
- Dashboards for researchers, organizations and administrators, with response-time metrics.
- Administrator area: user suspension, program oversight, categories and the
  audit log.
- Security: role-based permissions, Argon2 password hashing, sign-in lockout,
  enforced Content Security Policy, CSRF protection and security headers.
- Optional learning features: private practice cases, write-up challenges
  with automatic feedback, and an opt-in researcher showcase.

## Technology stack

Python 3.14 · Django 5.2 LTS · SQLite · Bootstrap 5.3 · django-csp ·
django-axes · Argon2 · Django test framework (714 tests) · Ruff

## What I built

Everything in it: requirements, data model, permissions, workflows,
interface and design system, security controls, demo data and the automated
test suite.
