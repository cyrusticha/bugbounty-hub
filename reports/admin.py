"""Development-only, read-only admin. Reports change only through
reports.services; the administrator area (G4) is the real oversight screen."""

from django.contrib import admin

from programs.admin import ReadOnlyAdmin, ReadOnlyInline

from .models import Message, Report, SeverityChange, StatusChange


class StatusChangeInline(ReadOnlyInline):
    model = StatusChange
    fields = ("from_status", "to_status", "actor", "reason", "created_at")
    readonly_fields = fields


class SeverityChangeInline(ReadOnlyInline):
    model = SeverityChange
    fields = ("from_severity", "to_severity", "actor", "reason", "created_at")
    readonly_fields = fields


class MessageInline(ReadOnlyInline):
    model = Message
    fields = ("author", "visibility", "body", "created_at")
    readonly_fields = fields


@admin.register(Report)
class ReportAdmin(ReadOnlyAdmin):
    list_display = ("reference", "title", "program", "status", "final_severity", "submitted_at")
    list_filter = ("status", "final_severity")
    search_fields = ("reference", "title")
    readonly_fields = [field.name for field in Report._meta.fields]
    inlines = [StatusChangeInline, SeverityChangeInline, MessageInline]
