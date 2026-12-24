from django.contrib import admin
from django.utils.html import format_html
from returns.models import ReturnedFaultyItem


@admin.register(ReturnedFaultyItem)
class ReturnedFaultyItemAdmin(admin.ModelAdmin):
    list_display = (
        'transaction_id', 'inventory_item', 'returned_quantity', 'physical_condition',
        'repair_status', 'division', 'returned_by_name', 'mrn_document_link', 'return_date',
    )
    list_filter = ('repair_status', 'physical_condition', 'return_source', 'division')
    list_select_related = ('inventory_item', 'outgoing_issue', 'division', 'department', 'railway_line', 'received_by', 'inspected_by')
    raw_id_fields = ('inventory_item', 'outgoing_issue', 'division', 'department', 'railway_line', 'received_by', 'inspected_by')
    readonly_fields = ('mrn_document_link',)
    search_fields = ('transaction_id', 'serial_number', 'returned_by_name', 'employee_id', 'inventory_item__inventory_id')

    @admin.display(description='MRN Document')
    def mrn_document_link(self, obj):
        if obj.supporting_document:
            return format_html('<a href="{}" target="_blank" rel="noopener">View MRN</a>', obj.supporting_document.url)
        return '-'
