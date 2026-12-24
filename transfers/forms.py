from django import forms
from accounts.forms import BootstrapFormMixin, apply_bounded_queryset
from inventory.models import InventoryDeviceSerial, InventoryItem
from inventory.utils import validate_document_file
from .models import InterDivisionTransfer


class InterDivisionTransferForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = InterDivisionTransfer
        fields = [
            'inventory_item',
            'quantity_transferred',
            'sending_division',
            'sending_department',
            'sending_location',
            'receiving_division',
            'receiving_department',
            'receiving_location',
            'receiving_storage_location',
            'transfer_date',
            'transfer_reason',
            'str_document',
            'dispatch_remarks',
        ]
        labels = {
            'sending_division': 'Sending Territory',
            'receiving_division': 'Receiving Territory',
            'str_document': 'STR (Stock Transfer Request) Document (PDF / JPG / JPEG)',
        }
        widgets = {
            'transfer_date': forms.DateInput(attrs={'type': 'date'}),
            'str_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg', 'data-doc-preview': '1'}),
        }

    def __init__(self, *args, **kwargs):
        self.selected_device_serial_ids = kwargs.pop('selected_device_serial_ids', None) or []
        super().__init__(*args, **kwargs)
        base_qs = (
            InventoryItem.objects.filter(available_quantity__gt=0)
            .exclude(inventory_status=InventoryItem.Status.SCRAPPED)
            .select_related('division', 'department')
            .order_by('inventory_id')
        )
        apply_bounded_queryset(
            self.fields['inventory_item'],
            base_qs,
            is_bound=self.is_bound,
            initial_val=self.initial.get('inventory_item'),
        )

    def clean(self):
        cleaned = super().clean()
        item = cleaned.get('inventory_item')
        qty = cleaned.get('quantity_transferred')
        send_div = cleaned.get('sending_division')
        recv_div = cleaned.get('receiving_division')
        send_dept = cleaned.get('sending_department')
        recv_dept = cleaned.get('receiving_department')
        recv_store = cleaned.get('receiving_storage_location')

        if send_div and recv_div and send_div.id == recv_div.id:
            self.add_error('receiving_division', 'Receiving division must be different from sending division.')

        if item:
            if send_div and item.division_id != send_div.id:
                self.add_error('sending_division', f'Selected item belongs to {item.division.division_name}.')
            if qty is not None:
                if qty <= 0:
                    self.add_error('quantity_transferred', 'Quantity must be greater than zero.')
                elif qty > item.available_quantity:
                    self.add_error('quantity_transferred', f'Only {item.available_quantity} available for transfer.')
                if item.item_type == InventoryItem.ItemType.SERIALIZED and not item.has_device_serials and qty != 1:
                    self.add_error('quantity_transferred', 'Serialized items must be transferred in quantity 1.')
                elif item.item_type == InventoryItem.ItemType.SERIALIZED and item.has_device_serials and qty > 0:
                    raw_ids = [int(x) for x in self.selected_device_serial_ids if str(x).isdigit()]
                    valid_cnt = InventoryDeviceSerial.objects.filter(
                        inventory_item=item,
                        pk__in=raw_ids,
                        status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
                        active_transfer__isnull=True,
                    ).count()
                    if valid_cnt != qty:
                        self.add_error(
                            'quantity_transferred',
                            f'Multi-unit serialized item {item.inventory_id} requires selecting {qty} available serial number(s) to transfer.',
                        )

        if send_div and send_dept and send_dept.division_id != send_div.id:
            self.add_error('sending_department', 'Sending department does not belong to the sending division.')
        if recv_div and recv_dept and recv_dept.division_id != recv_div.id:
            self.add_error('receiving_department', 'Receiving department does not belong to the receiving division.')
        if recv_div and recv_store and recv_store.division_id != recv_div.id:
            self.add_error('receiving_storage_location', 'Storage location does not belong to the receiving division.')

        return cleaned

    def clean_str_document(self):
        return validate_document_file(
            self.cleaned_data.get('str_document'),
            label='STR document',
        )


class InterDivisionTransferUpdateForm(InterDivisionTransferForm):
    """Admin edit form preserving transfer stock buckets while allowing route metadata & STR doc updates."""

    remove_str_document = forms.BooleanField(
        required=False,
        label='Remove current STR (Stock Transfer Request) document',
    )

    def __init__(self, *args, **kwargs):
        inst = kwargs.get('instance')
        super().__init__(*args, **kwargs)
        if inst and inst.pk:
            all_items = InventoryItem.objects.select_related('division', 'department').order_by('inventory_id')
            apply_bounded_queryset(self.fields['inventory_item'], all_items, is_bound=self.is_bound, initial_val=inst.inventory_item_id)
            for fname in ('inventory_item', 'quantity_transferred', 'sending_division', 'receiving_division'):
                if fname in self.fields:
                    self.fields[fname].disabled = True
            if inst.status == InterDivisionTransfer.Status.RECEIVED:
                for fname in ('receiving_department', 'receiving_storage_location'):
                    if fname in self.fields:
                        self.fields[fname].disabled = True

    def clean(self):
        cleaned = forms.ModelForm.clean(self)
        send_div = cleaned.get('sending_division') or (self.instance.sending_division if self.instance else None)
        recv_div = cleaned.get('receiving_division') or (self.instance.receiving_division if self.instance else None)
        send_dept = cleaned.get('sending_department')
        recv_dept = cleaned.get('receiving_department')
        recv_store = cleaned.get('receiving_storage_location')
        if send_div and send_dept and send_dept.division_id != send_div.id:
            self.add_error('sending_department', 'Sending department does not belong to the sending division.')
        if recv_div and recv_dept and recv_dept.division_id != recv_div.id:
            self.add_error('receiving_department', 'Receiving department does not belong to the receiving division.')
        if recv_div and recv_store and recv_store.division_id != recv_div.id:
            self.add_error('receiving_storage_location', 'Storage location does not belong to the receiving division.')
        return cleaned
