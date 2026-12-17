"""Development-only, read-only admin (the admin app is not installed in deployment).

Programs change only through programs.services. Categories are read-only until
the administrator area in Stage 8 (decision 14).
"""

from django.contrib import admin

from .models import Program, ProgramRevision, RewardTier, ScopeAsset, VulnerabilityCategory


class ReadOnlyAdmin(admin.ModelAdmin):
    actions = None

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ScopeAssetInline(ReadOnlyInline):
    model = ScopeAsset
    fields = ("asset_type", "identifier", "in_scope", "notes", "is_retired", "retired_at")
    readonly_fields = fields


class RewardTierInline(ReadOnlyInline):
    model = RewardTier
    fields = ("severity", "currency", "min_amount_minor", "max_amount_minor")
    readonly_fields = fields


@admin.register(Program)
class ProgramAdmin(ReadOnlyAdmin):
    list_display = ("title", "organization", "status", "current_revision", "created_at")
    list_filter = ("status",)
    search_fields = ("title", "slug", "organization__name")
    readonly_fields = [field.name for field in Program._meta.fields]
    inlines = [ScopeAssetInline, RewardTierInline]


@admin.register(VulnerabilityCategory)
class VulnerabilityCategoryAdmin(ReadOnlyAdmin):
    list_display = ("name", "group", "cwe_ids", "is_active", "sort_order")
    list_filter = ("group", "is_active")
    search_fields = ("name", "cwe_ids")
    fields = ("name", "group", "cwe_ids", "description", "is_active", "sort_order")
    readonly_fields = fields


@admin.register(ProgramRevision)
class ProgramRevisionAdmin(ReadOnlyAdmin):
    """Revisions can never be changed or deleted (D12)."""

    list_display = ("program", "number", "created_by", "created_at")
    search_fields = ("program__title",)
    fields = ("program", "number", "snapshot", "created_by", "created_at")
    readonly_fields = fields
