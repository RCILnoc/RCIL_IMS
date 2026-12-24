from django.contrib import admin
from django.utils.html import format_html
from transfers.models import InterDivisionTransfer


@admin.register(InterDivisionTransfer)
class InterDivisionTransferAdmin(admin.ModelAdmin):
    list_display = (
        'transfer_id', 'inventory_item', 'quantity_transferred',
        'sending_division', 'receiving_division', 'str_document_link', 'status', 'transfer_date',
    )
    list_filter = ('status', 'sending_division', 'receiving_division')
    list_select_related = (
        'inventory_item', 'destination_inventory_item', 'sending_division',
        'receiving_division', 'sending_department', 'receiving_department',
        'receiving_storage_location', 'dispatched_by', 'received_by', 'created_by',
    )
    raw_id_fields = (
        'inventory_item', 'destination_inventory_item', 'sending_division',
        'receiving_division', 'sending_department', 'receiving_department',
        'receiving_storage_location', 'dispatched_by', 'received_by', 'created_by',
    )
    readonly_fields = ('str_document_link',)
    search_fields = ('transfer_id', 'inventory_item__inventory_id', 'inventory_item__item_name')

    @admin.display(description='STR Document')
    def str_document_link(self, obj):
        if obj.str_document:
            return format_html('<a href="{}" target="_blank" rel="noopener">View STR</a>', obj.str_document.url)
        return '-'
