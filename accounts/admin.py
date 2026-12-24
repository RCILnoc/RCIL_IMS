from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import CustomUser, SystemSetting


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'email', 'role', 'employee_id', 'division', 'is_active')
    list_filter = ('role', 'is_active', 'division')
    list_select_related = ('division', 'department')
    raw_id_fields = ('division', 'department')
    fieldsets = UserAdmin.fieldsets + (
        ('Railway Operations Role & Assignment', {
            'fields': ('role', 'employee_id', 'designation', 'phone_number', 'division', 'department'),
        }),
    )


admin.site.register(SystemSetting)
