from django.contrib import admin
from django.utils.html import format_html
from inventory.models import (
    InventoryAttachment,
    InventoryDeviceSerial,
    InventoryItem,
    ItemCategory,
    SequenceCounter,
    StockLedger,
)


def _admin_doc_link(file_field, empty_label='-'):
    if not file_field or not getattr(file_field, 'name', ''):
        return empty_label
    return format_html('<a href="{}" target="_blank" rel="noopener">View Document</a>', file_field.url)


@admin.register(SequenceCounter)
class SequenceCounterAdmin(admin.ModelAdmin):
    list_display = ('sequence_key', 'last_value', 'updated_at')
    search_fields = ('sequence_key',)


@admin.register(ItemCategory)
class ItemCategoryAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')


class InventoryDeviceSerialInline(admin.TabularInline):
    model = InventoryDeviceSerial
    extra = 0
    fields = ('unit_index', 'device_serial_number', 'serial_number', 'created_by', 'created_at', 'updated_at')
    readonly_fields = ('created_by', 'created_at', 'updated_at')


class InventoryAttachmentInline(admin.TabularInline):
    model = InventoryAttachment
    extra = 0
    fields = ('title', 'file', 'uploaded_by', 'uploaded_at')
    readonly_fields = ('uploaded_by', 'uploaded_at')


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = (
        'inventory_id', 'item_name', 'item_type', 'serial_number',
        'division', 'department', 'initial_stock_quantity', 'available_quantity',
        'warranty_invoice_link', 'inventory_status',
    )
    list_filter = ('item_type', 'inventory_status', 'inventory_condition', 'division')
    list_select_related = ('category', 'division', 'department', 'railway_line', 'storage_location', 'created_by', 'warranty_invoice_uploaded_by')
    raw_id_fields = ('category', 'division', 'department', 'railway_line', 'storage_location', 'created_by', 'warranty_invoice_uploaded_by')
    readonly_fields = ('purchase_order_link', 'warranty_invoice_link', 'warranty_invoice_uploaded_by', 'warranty_invoice_uploaded_at')
    search_fields = (
        'inventory_id', 'item_name', 'serial_number', 'device_serial_number', 'master_serial_number',
        'device_serials__serial_number', 'device_serials__device_serial_number',
        'vendor_name', 'purchase_order_number', 'part_number', 'manufacturer',
    )
    inlines = [InventoryDeviceSerialInline, InventoryAttachmentInline]

    @admin.display(description='PO Document')
    def purchase_order_link(self, obj):
        return _admin_doc_link(obj.purchase_order_document, 'No PO document')

    @admin.display(description='Warranty Invoice')
    def warranty_invoice_link(self, obj):
        return _admin_doc_link(obj.warranty_invoice_document, 'No Warranty Invoice')


@admin.register(InventoryDeviceSerial)
class InventoryDeviceSerialAdmin(admin.ModelAdmin):
    list_display = ('inventory_item', 'unit_index', 'device_serial_number', 'serial_number', 'created_by', 'created_at', 'updated_at')
    list_select_related = ('inventory_item', 'created_by')
    raw_id_fields = ('inventory_item', 'created_by')
    search_fields = ('serial_number', 'device_serial_number', 'inventory_item__inventory_id', 'inventory_item__master_serial_number', 'inventory_item__item_name')


@admin.register(InventoryAttachment)
class InventoryAttachmentAdmin(admin.ModelAdmin):
    list_display = ('inventory_item', 'title', 'file_link', 'uploaded_by', 'uploaded_at')
    list_select_related = ('inventory_item', 'uploaded_by')
    raw_id_fields = ('inventory_item', 'uploaded_by')
    search_fields = ('title', 'file', 'inventory_item__inventory_id', 'inventory_item__item_name')

    @admin.display(description='File')
    def file_link(self, obj):
        return _admin_doc_link(obj.file, '-')


@admin.register(StockLedger)
class StockLedgerAdmin(admin.ModelAdmin):
    list_display = (
        'ledger_id', 'inventory_item', 'transaction_type', 'reference_id',
        'quantity_changed', 'available_after', 'total_after', 'division', 'performed_by', 'created_at',
    )
    list_filter = ('transaction_type', 'division')
    list_select_related = ('inventory_item', 'division', 'performed_by')
    raw_id_fields = ('inventory_item', 'division', 'performed_by')
    search_fields = ('ledger_id', 'reference_id', 'inventory_item__inventory_id', 'inventory_item__item_name')
