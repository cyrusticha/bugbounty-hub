"""Development-only, read-only admin (the admin app is not installed in deployment).

Organizations and memberships are created only through organizations.services,
so the audit entry is always written; nothing here can add, change or delete them.
"""

from django.contrib import admin

from .models import Organization, OrganizationMembership


class ReadOnlyAdmin(admin.ModelAdmin):
    actions = None

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class MembershipInline(admin.TabularInline):
    model = OrganizationMembership
    fields = ("user", "role", "created_at")
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Organization)
class OrganizationAdmin(ReadOnlyAdmin):
    list_display = ("name", "slug", "is_suspended", "created_at")
    list_filter = ("is_suspended",)
    search_fields = ("name", "slug")
    fields = ("name", "slug", "description", "website", "is_suspended", "created_at", "updated_at")
    readonly_fields = fields
    inlines = [MembershipInline]


@admin.register(OrganizationMembership)
class OrganizationMembershipAdmin(ReadOnlyAdmin):
    list_display = ("organization", "user", "role", "created_at")
    list_filter = ("role",)
    search_fields = ("organization__name", "user__email")
    fields = ("organization", "user", "role", "created_at")
    readonly_fields = fields
