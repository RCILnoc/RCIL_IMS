from django.contrib import admin
from audit.models import ActivityLog


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'username', 'module', 'action', 'inventory_id', 'transaction_id', 'ip_address')
    list_filter = ('action', 'module')
    list_select_related = ('user',)
    raw_id_fields = ('user',)
    search_fields = ('username', 'inventory_id', 'transaction_id', 'remarks')
    readonly_fields = ('created_at',)
