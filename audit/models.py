"""
Audit log: one row per security-relevant or important workflow event.

Append-only at the application level: rows can be created, never edited or
deleted, through the model, its querysets or the Django admin site.
This does NOT protect against direct changes to the database file, raw SQL,
`manage.py dbshell`, migrations or restoring a backup. See DEVELOPMENT_STATUS.md.
"""

from django.conf import settings
from django.db import models


class AuditLogImmutableError(Exception):
    """Raised when code tries to change or delete an audit entry."""


class AuditLogQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise AuditLogImmutableError("Audit log entries cannot be updated.")

    def delete(self):
        raise AuditLogImmutableError("Audit log entries cannot be deleted.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise AuditLogImmutableError("Audit log entries cannot be updated.")

    def update_or_create(self, defaults=None, create_defaults=None, **kwargs):
        raise AuditLogImmutableError("Audit log entries cannot be updated.")


class AuditLog(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_actions",
        help_text="Who did it. Empty for anonymous or system events.",
    )
    action = models.CharField(max_length=64, help_text="Event code such as auth.login.")
    target_type = models.CharField(max_length=64, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    summary = models.CharField(
        max_length=255, blank=True, help_text="Fixed wording; never passwords, secrets or evidence."
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = AuditLogQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["created_at"], name="audit_created_at_idx"),
            models.Index(fields=["action"], name="audit_action_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=~models.Q(action=""), name="audit_action_not_empty"),
        ]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action}"

    def save(self, *args, **kwargs):
        if self.pk is not None and not self._state.adding:
            raise AuditLogImmutableError("Audit log entries cannot be updated.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AuditLogImmutableError("Audit log entries cannot be deleted.")
