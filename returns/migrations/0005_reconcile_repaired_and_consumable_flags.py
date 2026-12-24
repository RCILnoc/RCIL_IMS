from django.db import migrations
from django.utils import timezone


def _recompute_status(item):
    total = (
        item.available_quantity
        + item.issued_quantity
        + item.returned_inspection_quantity
        + item.faulty_quantity
        + item.under_repair_quantity
        + item.in_transit_quantity
    )
    item.total_quantity = total
    if total == 0 and item.scrapped_quantity > 0:
        item.inventory_status = 'SCRAPPED'
        item.inventory_condition = 'BEYOND_REPAIR'
    elif item.item_type == 'SERIALIZED' and total == 1:
        if item.available_quantity == 1:
            item.inventory_status = 'AVAILABLE'
        elif item.issued_quantity == 1:
            item.inventory_status = 'ISSUED'
        elif item.in_transit_quantity == 1:
            item.inventory_status = 'IN_TRANSIT'
        elif item.under_repair_quantity == 1:
            item.inventory_status = 'UNDER_REPAIR'
        elif item.faulty_quantity == 1:
            item.inventory_status = 'FAULTY'
        elif item.returned_inspection_quantity == 1:
            item.inventory_status = 'RETURNED_INSPECTION'
    else:
        if item.available_quantity > 0:
            if (
                item.item_type == 'CONSUMABLE'
                and item.minimum_stock_level > 0
                and item.available_quantity <= item.minimum_stock_level
            ):
                item.inventory_status = 'LOW_STOCK'
            else:
                item.inventory_status = 'AVAILABLE'
        elif item.issued_quantity > 0:
            item.inventory_status = 'ISSUED'
        elif item.in_transit_quantity > 0:
            item.inventory_status = 'IN_TRANSIT'
        elif item.under_repair_quantity > 0:
            item.inventory_status = 'UNDER_REPAIR'
        elif item.faulty_quantity > 0:
            item.inventory_status = 'FAULTY'
        elif item.returned_inspection_quantity > 0:
            item.inventory_status = 'RETURNED_INSPECTION'
        else:
            item.inventory_status = 'OUT_OF_STOCK'


def reconcile_forward(apps, schema_editor):
    ReturnedFaultyItem = apps.get_model('returns', 'ReturnedFaultyItem')
    InventoryItem = apps.get_model('inventory', 'InventoryItem')
    InventoryDeviceSerial = apps.get_model('inventory', 'InventoryDeviceSerial')

    now = timezone.now()
    for ret in ReturnedFaultyItem.objects.filter(repair_status='REPAIR_COMPLETED').select_related('inventory_item'):
        item = InventoryItem.objects.get(pk=ret.inventory_item_id)
        qty = ret.returned_quantity
        if item.under_repair_quantity >= qty:
            item.under_repair_quantity -= qty
            item.available_quantity += qty
            if item.item_type == 'SERIALIZED':
                item.inventory_condition = 'GOOD'
            _recompute_status(item)
            item.save()
        if ret.resolved_at is None:
            ret.resolved_at = now
            ret.save(update_fields=['resolved_at'])

    for item in InventoryItem.objects.filter(item_type='CONSUMABLE', has_device_serials=True):
        if not InventoryDeviceSerial.objects.filter(inventory_item_id=item.pk).exists():
            item.has_device_serials = False
            item.save(update_fields=['has_device_serials'])


class Migration(migrations.Migration):

    dependencies = [
        ('returns', '0004_alter_returnedfaultyitem_serial_number'),
        ('inventory', '0006_inventorydeviceserial_active_return_and_more'),
    ]

    operations = [
        migrations.RunPython(reconcile_forward, migrations.RunPython.noop),
    ]
