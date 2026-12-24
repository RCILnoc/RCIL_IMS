from django.contrib import admin
from django.utils.html import format_html
from inward.models import InwardReceipt


@admin.register(InwardReceipt)
class InwardReceiptAdmin(admin.ModelAdmin):
    list_display = (
        'transaction_id', 'inventory_item', 'inward_type', 'quantity_received',
        'accepted_quantity', 'rejected_quantity', 'inspection_status',
        'receiving_division', 'po_document_link', 'stock_posted', 'received_date',
    )
    list_filter = ('inward_type', 'inspection_status', 'stock_posted', 'receiving_division')
    list_select_related = (
        'inventory_item', 'item_category', 'source_division', 'source_department',
        'receiving_division', 'department', 'railway_line', 'received_by', 'inspected_by',
    )
    raw_id_fields = (
        'inventory_item', 'item_category', 'source_division', 'source_department',
        'receiving_division', 'department', 'railway_line', 'received_by', 'inspected_by',
    )
    readonly_fields = ('po_document_link',)
    search_fields = ('transaction_id', 'supplier_vendor', 'invoice_number', 'purchase_order_number', 'inventory_item__inventory_id')

    @admin.display(description='Purchase Order (PO)')
    def po_document_link(self, obj):
        if obj.supporting_document:
            return format_html('<a href="{}" target="_blank" rel="noopener">View PO</a>', obj.supporting_document.url)
        return '-'
