from django import forms
from accounts.forms import BootstrapFormMixin, apply_bounded_queryset
from inventory.models import InventoryItem, ItemCategory
from inventory.utils import validate_document_file
from .models import InwardReceipt


class InwardReceiptForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = InwardReceipt
        fields = [
            'inventory_item',
            'item_category',
            'inward_type',
            'quantity_received',
            'inspection_status',
            'accepted_quantity',
            'received_from',
            'source_division',
            'source_department',
            'source_location',
            'supplier_vendor',
            'purchase_order_number',
            'invoice_number',
            'receiving_division',
            'department',
            'railway_line',
            'receiving_location',
            'received_date',
            'reason_for_receiving',
            'item_condition',
            'supporting_document',
            'remarks',
        ]
        labels = {
            'source_division': 'Source Territory',
            'receiving_division': 'Receiving Territory',
            'supporting_document': 'Purchase Order (PO) Document (PDF / JPG / JPEG)',
        }
        widgets = {
            'received_date': forms.DateInput(attrs={'type': 'date'}),
            'supporting_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg', 'data-doc-preview': '1'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        base_qs = InventoryItem.objects.select_related('division', 'category').order_by('inventory_id')
        apply_bounded_queryset(
            self.fields['inventory_item'],
            base_qs,
            is_bound=self.is_bound,
            initial_val=self.initial.get('inventory_item'),
        )
        self.fields['item_category'].queryset = ItemCategory.objects.filter(is_active=True).order_by('name')
        self.fields['item_category'].required = False
        self.fields['item_category'].help_text = 'Defaults to the selected inventory item category if left blank.'
        self.fields['accepted_quantity'].required = False
        self.fields['accepted_quantity'].help_text = 'Required only when finalizing Partial Acceptance via the Inspection Gate.'
        if not (self.instance and self.instance.pk):
            self.fields['inspection_status'].choices = [
                (InwardReceipt.InspectionStatus.PENDING_INSPECTION, 'Pending Inspection'),
                (InwardReceipt.InspectionStatus.RECEIVED, 'Received (Uninspected)'),
            ]
            self.fields['inspection_status'].initial = InwardReceipt.InspectionStatus.PENDING_INSPECTION
            self.fields['accepted_quantity'].initial = 0

    def clean(self):
        cleaned = super().clean()
        item = cleaned.get('inventory_item')
        qty = cleaned.get('quantity_received')
        status = cleaned.get('inspection_status')
        acc = cleaned.get('accepted_quantity') or 0
        division = cleaned.get('receiving_division')
        department = cleaned.get('department')
        railway_line = cleaned.get('railway_line')
        src_div = cleaned.get('source_division')
        src_dept = cleaned.get('source_department')

        if qty is not None and qty <= 0:
            self.add_error('quantity_received', 'Quantity received must be greater than zero.')
        if not (self.instance and self.instance.pk) and status not in (
            InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            InwardReceipt.InspectionStatus.RECEIVED,
        ):
            self.add_error(
                'inspection_status',
                'New inward receipts must start as Pending Inspection or Received (Uninspected) before Inspection Gate approval.',
            )
        if item and item.item_type == InventoryItem.ItemType.SERIALIZED and not item.has_device_serials and qty is not None and qty != 1:
            self.add_error('quantity_received', 'Serialized items can only receive quantity 1.')
        if status == InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED and qty:
            if acc <= 0 or acc >= qty:
                self.add_error('accepted_quantity', f'Accepted quantity must be between 1 and {qty - 1}.')
        if item and division and item.division_id != division.id:
            self.add_error('receiving_division', f'Selected item belongs to {item.division.division_name}.')
        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the receiving division.')
        if division and railway_line and railway_line.division_id != division.id:
            self.add_error('railway_line', 'Selected railway line does not belong to the receiving division.')
        if src_div and src_dept and src_dept.division_id != src_div.id:
            self.add_error('source_department', 'Source department does not belong to the selected source division.')
        return cleaned

    def clean_supporting_document(self):
        return validate_document_file(
            self.cleaned_data.get('supporting_document'),
            label='Purchase Order (PO) document',
        )


class InwardReceiptUpdateForm(InwardReceiptForm):
    """Admin edit form for InwardReceipt keeping posted stock buckets consistent."""

    remove_supporting_document = forms.BooleanField(
        required=False,
        label='Remove current Purchase Order (PO) document',
    )

    def __init__(self, *args, **kwargs):
        initial_item = kwargs.get('instance').inventory_item_id if kwargs.get('instance') else None
        super().__init__(*args, **kwargs)
        if initial_item and not self.is_bound:
            base_qs = InventoryItem.objects.select_related('division', 'category').order_by('inventory_id')
            apply_bounded_queryset(self.fields['inventory_item'], base_qs, is_bound=False, initial_val=initial_item)
        if self.instance and self.instance.pk:
            # Lock stock-posting / relational key fields so ledger integrity cannot drift; Inspection Gate handles stock acceptance.
            locked = ['inventory_item', 'receiving_division', 'inspection_status', 'accepted_quantity']
            if self.instance.stock_posted:
                locked.append('quantity_received')
            for fname in locked:
                if fname in self.fields:
                    self.fields[fname].disabled = True

    def clean(self):
        cleaned = super().clean()
        if self.instance and self.instance.pk and not self.instance.stock_posted:
            qty = cleaned.get('quantity_received') or self.instance.quantity_received
            if self.instance.inspection_status == InwardReceipt.InspectionStatus.REJECTED:
                self.instance.rejected_quantity = qty
            else:
                self.instance.rejected_quantity = 0
        return cleaned


class InwardInspectionForm(BootstrapFormMixin, forms.Form):
    INSPECTION_DECISIONS = [
        (InwardReceipt.InspectionStatus.APPROVED, 'Approve Full Quantity (Add to Available Stock)'),
        (InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED, 'Partially Accept (Add Accepted Qty Only)'),
        (InwardReceipt.InspectionStatus.REJECTED, 'Reject Receipt (Do Not Add to Available Stock)'),
    ]
    inspection_status = forms.ChoiceField(choices=INSPECTION_DECISIONS)
    accepted_quantity = forms.IntegerField(min_value=0, required=False, initial=0)
    remarks = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), required=False)
