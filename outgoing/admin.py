from django.contrib import admin
from django.utils.html import format_html
from outgoing.models import OutgoingIssue


@admin.register(OutgoingIssue)
class OutgoingIssueAdmin(admin.ModelAdmin):
    list_display = (
        'transaction_id', 'inventory_item', 'quantity_issued', 'quantity_returned',
        'recipient_name', 'employee_id', 'division', 'challan_link', 'status', 'issue_date',
    )
    list_filter = ('status', 'division', 'issue_date')
    list_select_related = ('inventory_item', 'division', 'department', 'railway_line', 'issued_by')
    raw_id_fields = ('inventory_item', 'division', 'department', 'railway_line', 'issued_by')
    readonly_fields = ('challan_link',)
    search_fields = ('transaction_id', 'serial_number', 'recipient_name', 'employee_id', 'inventory_item__inventory_id')

    @admin.display(description='Delivery Challan')
    def challan_link(self, obj):
        if obj.delivery_challan_document:
            return format_html('<a href="{}" target="_blank" rel="noopener">View Challan</a>', obj.delivery_challan_document.url)
        return '-'
