"""Development-only Django admin for accounts (the admin app is not installed in deployment)."""

from django.contrib import admin

from audit.services import record_event

from .models import User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    """Read-mostly. Users are created by registration or createsuperuser, never here,
    and nobody can grant administrator rights or delete an account from this screen."""

    list_display = ("email", "display_name", "is_active", "is_staff", "date_joined", "last_login")
    list_filter = ("is_active", "is_staff")
    search_fields = ("email", "display_name")
    ordering = ("-date_joined",)
    fields = (
        "email",
        "display_name",
        "bio",
        "is_active",
        "suspended_reason",
        "is_staff",
        "is_superuser",
        "date_joined",
        "last_login",
    )
    readonly_fields = ("email", "is_staff", "is_superuser", "date_joined", "last_login")
    actions = None

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        """An administrator cannot suspend their own account (the field is not in the form)."""
        readonly = tuple(super().get_readonly_fields(request, obj))
        if obj is not None and obj.pk == request.user.pk:
            readonly += ("is_active",)
        return readonly

    def save_model(self, request, obj, form, change):
        """Save normally, then audit a real change of is_active.

        Django's admin wraps this in one transaction, so if the audit entry
        cannot be written the change is rolled back too. Summaries are fixed
        wording: no email, display name, password hash or suspension reason.
        """
        was_active = None
        if change:
            was_active = User.objects.filter(pk=obj.pk).values_list("is_active", flat=True).first()
        super().save_model(request, obj, form, change)
        if was_active is None or was_active == obj.is_active:
            return
        if obj.is_active:
            action, summary = "account.reactivated", "Account reactivated by an administrator"
        else:
            action, summary = "account.suspended", "Account suspended by an administrator"
        record_event(action, actor=request.user, target=obj, summary=summary, request=request)
