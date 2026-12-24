from django import forms
from accounts.forms import BootstrapFormMixin, apply_bounded_queryset
from inventory.models import InventoryDeviceSerial, InventoryItem
from inventory.services import _parse_serial_tokens
from inventory.utils import validate_document_file
from .models import OutgoingIssue


class OutgoingIssueForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = OutgoingIssue
        fields = [
            'inventory_item',
            'serial_number',
            'quantity_issued',
            'recipient_name',
            'employee_id',
            'email',
            'mobile_number',
            'designation',
            'division',
            'department',
            'railway_line',
            'station_location',
            'issue_date',
            'expected_return_date',
            'purpose_of_issue',
            'delivery_challan_document',
            'handover_remarks',
            'status',
        ]
        labels = {
            'division': 'Territory',
            'delivery_challan_document': 'Delivery Challan (PDF / JPG / JPEG)',
        }
        widgets = {
            'serial_number': forms.TextInput(attrs={
                'placeholder': 'Select available serial(s) below or add new serial number(s)',
            }),
            'issue_date': forms.DateInput(attrs={'type': 'date'}),
            'expected_return_date': forms.DateInput(attrs={'type': 'date'}),
            'delivery_challan_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg', 'data-doc-preview': '1'}),
        }

    def __init__(self, *args, **kwargs):
        self.selected_device_serial_ids = kwargs.pop('selected_device_serial_ids', None) or []
        self.new_serial_numbers = kwargs.pop('new_serial_numbers', None) or []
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
        self.fields['status'].choices = [
            (OutgoingIssue.Status.ISSUED, 'Issued'),
            (OutgoingIssue.Status.IN_USE, 'In Use'),
        ]

    def clean(self):
        cleaned = super().clean()
        item = cleaned.get('inventory_item')
        qty = cleaned.get('quantity_issued')
        division = cleaned.get('division')
        department = cleaned.get('department')
        railway_line = cleaned.get('railway_line')
        issue_date = cleaned.get('issue_date')
        expected_return_date = cleaned.get('expected_return_date')

        if item and qty is not None:
            if qty <= 0:
                self.add_error('quantity_issued', 'Quantity issued must be at least 1.')
            elif qty > item.available_quantity:
                self.add_error(
                    'quantity_issued',
                    f'Cannot issue {qty}; only {item.available_quantity} available for {item.inventory_id}.',
                )
            if item.item_type == InventoryItem.ItemType.SERIALIZED and not item.has_device_serials and qty != 1:
                self.add_error('quantity_issued', 'Serialized items must be issued in quantity 1.')
            elif qty > 0:
                raw_ids = [int(x) for x in self.selected_device_serial_ids if str(x).isdigit()]
                selected_rows = list(
                    InventoryDeviceSerial.objects.filter(inventory_item=item, pk__in=raw_ids)
                ) if raw_ids else []
                selected_sn_lower = {r.serial_number.lower() for r in selected_rows}
                extra_tokens = []
                seen_extra = set(selected_sn_lower)
                for raw_sn in list(self.new_serial_numbers) + [cleaned.get('serial_number') or '']:
                    for tok in _parse_serial_tokens(raw_sn):
                        key = tok.lower()
                        if key not in seen_extra:
                            seen_extra.add(key)
                            extra_tokens.append(tok)
                total_serials = len(selected_rows) + len(extra_tokens)
                if item.item_type == InventoryItem.ItemType.SERIALIZED and item.has_device_serials:
                    if total_serials != qty:
                        self.add_error(
                            'serial_number',
                            f'Serialized item {item.inventory_id} requires selecting or adding {qty} unique serial number(s) (currently {total_serials}).',
                        )
                elif total_serials > qty:
                    self.add_error(
                        'serial_number',
                        f'Entered/selected {total_serials} serial number(s) cannot exceed quantity issued ({qty}).',
                    )

        if item and division and item.division_id != division.id:
            self.add_error('division', f'Selected item belongs to {item.division.division_name}.')
        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen division.')
        if division and railway_line and railway_line.division_id != division.id:
            self.add_error('railway_line', 'Selected railway line does not belong to the chosen division.')
        if issue_date and expected_return_date and expected_return_date < issue_date:
            self.add_error('expected_return_date', 'Expected return date cannot be earlier than issue date.')
        return cleaned

    def clean_delivery_challan_document(self):
        return validate_document_file(
            self.cleaned_data.get('delivery_challan_document'),
            label='Delivery Challan document',
        )


class OutgoingIssueUpdateForm(OutgoingIssueForm):
    """Admin edit form preserving issued stock bucket integrity while allowing metadata & challan edits."""

    remove_delivery_challan_document = forms.BooleanField(
        required=False,
        label='Remove current Delivery Challan document',
    )

    def __init__(self, *args, **kwargs):
        inst = kwargs.get('instance')
        super().__init__(*args, **kwargs)
        if inst and inst.pk:
            # Ensure existing item remains selectable even if available_quantity is now 0
            all_qs = InventoryItem.objects.select_related('division', 'department').order_by('inventory_id')
            apply_bounded_queryset(
                self.fields['inventory_item'],
                all_qs,
                is_bound=self.is_bound,
                initial_val=inst.inventory_item_id,
            )
            self.fields['inventory_item'].disabled = True
            self.fields['quantity_issued'].disabled = True
            self.fields['division'].disabled = True
            if (
                inst.inventory_item.has_device_serials
                or inst.inventory_item.item_type == InventoryItem.ItemType.SERIALIZED
            ):
                self.fields['serial_number'].disabled = True
                self.fields['serial_number'].help_text = 'Serial assignments are locked on serialized issues to stay synced with the Serial Vault.'
            if inst.status not in (OutgoingIssue.Status.ISSUED, OutgoingIssue.Status.IN_USE):
                self.fields['status'].choices = [(inst.status, inst.get_status_display())]
                self.fields['status'].disabled = True

    def clean(self):
        cleaned = forms.ModelForm.clean(self)
        division = cleaned.get('division') or (self.instance.division if self.instance else None)
        department = cleaned.get('department')
        railway_line = cleaned.get('railway_line')
        issue_date = cleaned.get('issue_date')
        expected_return_date = cleaned.get('expected_return_date')

        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen division.')
        if division and railway_line and railway_line.division_id != division.id:
            self.add_error('railway_line', 'Selected railway line does not belong to the chosen division.')
        if issue_date and expected_return_date and expected_return_date < issue_date:
            self.add_error('expected_return_date', 'Expected return date cannot be earlier than issue date.')
        return cleaned
