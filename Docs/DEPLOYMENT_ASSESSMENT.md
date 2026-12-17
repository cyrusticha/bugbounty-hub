# Deployment assessment

Prepared 17 December 2026. This is an assessment only. Nothing has been
deployed, and none of the work below has been started.

## 1. Done and verified (local use)

These items were checked in a local release-readiness check on 17 December 2026:

- **Code:** all planned development milestones complete, with 714 automated tests passing.
- **Checks:** `ruff` clean; `manage.py check` clean; `check --deploy` shows only the deliberate HSTS-preload warning (W021).
- **Dependencies:** `pip-audit` reports no known vulnerabilities in the pinned dependencies.
- **Setup:** the documented setup works on a fresh database, and the demo rebuilds with `reset_demo`.
- **Security controls:** role-based permissions and a permission-matrix test; Argon2 passwords; sign-in lockout; registration rate limit; enforced Content Security Policy; CSRF protection; security headers; append-only audit log.
- **Deployment settings:** `config/settings/deployment.py` turns `DEBUG` off and enables HTTPS redirect, HSTS and secure cookies. It also removes the development admin site. These settings have only been checked by `check --deploy`; they have never run on a server.

## 2. Not done or not tested

Nothing below has been tested. Each item is needed before public production use.

| Area | What is needed | Status |
| --- | --- | --- |
| Hosting | Choose a host; run Django behind a production server (for example Gunicorn or Waitress behind a reverse proxy). `runserver` is development-only. | Not started |
| Database | Move from SQLite to PostgreSQL, as the settings note plans. The `postgresql_triggers` migrations exist, but have never run against PostgreSQL. Backups and restore tests are also needed. | Not tested |
| HTTPS and domain | A domain, a TLS certificate, and the proxy configuration (`SECURE_PROXY_SSL_HEADER` is deliberately unset). Decide on HSTS preload at launch. | Not started |
| Secrets | Production `DJANGO_SECRET_KEY` and other values held in the host's secret store, never in files. | Not started |
| Static files | Run `collectstatic` and serve `staticfiles/` from the proxy or a static-file service. | Not tested |
| Email | No email is sent today. Password reset by email, account verification and notifications would need an email service and new work. | Not built |
| File attachments | Evidence is text only. Secure uploads (scanning, size and type limits, private storage) were deferred. | Not built |
| Payments | Rewards are records only. Real payouts would need a payment provider, compliance work and new features. | Out of scope |
| Logging and monitoring | Structured logs, error alerting, uptime checks and audit-log retention. | Not started |
| Rate limiting at the edge | Lockout and the registration limit trust `REMOTE_ADDR`. Behind a proxy, the client address must be set correctly, and wider rate limiting added. | Not configured |
| Legal and policy | Terms of service, privacy policy, safe-harbour and disclosure terms, and data-protection review for any real personal data. | Not started |
| Security testing | An independent security review or penetration test of the deployed system. | Not done |
| Operations | Deployment procedure, migration plan, rollback, and a decision on the optional learning features (all off by default). | Not started |

## 3. Recommendation

Present the project as a complete, tested local application, with live
screenshots and the repository. A public deployment is a separate project:
it needs the host, database and secrets decisions above, and should start
only as a deliberate, separately planned step.
