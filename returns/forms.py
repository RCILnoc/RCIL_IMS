from django import forms
from accounts.forms import BootstrapFormMixin, apply_bounded_queryset
from inventory.models import InventoryItem
from inventory.services import get_allowed_return_transitions
from inventory.utils import validate_document_file
from outgoing.models import OutgoingIssue
from .models import ReturnedFaultyItem


class ReturnedFaultyForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = ReturnedFaultyItem
        fields = [
            'outgoing_issue',
            'inventory_item',
            'serial_number',
            'return_source',
            'returned_quantity',
            'returned_by_name',
            'employee_id',
            'email',
            'division',
            'department',
            'railway_line',
            'station_location',
            'original_issue_date',
            'return_date',
            'reason_for_return',
            'physical_condition',
            'fault_description',
            'supporting_document',
            'final_remarks',
        ]
        labels = {
            'division': 'Territory',
            'supporting_document': 'Material Return Note (MRN) Document (PDF / JPG / JPEG)',
        }
        widgets = {
            'original_issue_date': forms.DateInput(attrs={'type': 'date'}),
            'return_date': forms.DateInput(attrs={'type': 'date'}),
            'supporting_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg', 'data-doc-preview': '1'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        base_out_qs = (
            OutgoingIssue.objects.exclude(status__in=[OutgoingIssue.Status.FULLY_RETURNED, OutgoingIssue.Status.CANCELLED])
            .select_related('inventory_item')
            .order_by('-issue_date')
        )
        apply_bounded_queryset(
            self.fields['outgoing_issue'],
            base_out_qs,
            is_bound=self.is_bound,
            initial_val=self.initial.get('outgoing_issue'),
        )
        self.fields['outgoing_issue'].required = False
        base_item_qs = InventoryItem.objects.select_related('division', 'department').order_by('inventory_id')
        apply_bounded_queryset(
            self.fields['inventory_item'],
            base_item_qs,
            is_bound=self.is_bound,
            initial_val=self.initial.get('inventory_item'),
        )

    def clean(self):
        cleaned = super().clean()
        item = cleaned.get('inventory_item')
        issue = cleaned.get('outgoing_issue')
        qty = cleaned.get('returned_quantity')
        source = cleaned.get('return_source')
        division = cleaned.get('division')
        department = cleaned.get('department')
        railway_line = cleaned.get('railway_line')

        if qty is not None and qty <= 0:
            self.add_error('returned_quantity', 'Returned quantity must be greater than zero.')

        if issue and item:
            if issue.inventory_item_id != item.id:
                self.add_error('outgoing_issue', 'Selected outgoing issue belongs to a different inventory item.')
            elif qty and qty > issue.remaining_quantity:
                self.add_error(
                    'returned_quantity',
                    f'Cannot return {qty}; only {issue.remaining_quantity} remaining on {issue.transaction_id}.',
                )
        elif item and qty:
            if source == ReturnedFaultyItem.ReturnSource.FROM_ISSUED and qty > item.issued_quantity:
                self.add_error(
                    'returned_quantity',
                    f'Item currently has only {item.issued_quantity} issued unit(s).',
                )
            elif source == ReturnedFaultyItem.ReturnSource.FROM_STORE and qty > item.available_quantity:
                self.add_error(
                    'returned_quantity',
                    f'Item currently has only {item.available_quantity} available store unit(s).',
                )

        if item and division and item.division_id != division.id:
            self.add_error('division', f'Selected item belongs to {item.division.division_name}.')
        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen division.')
        if division and railway_line and railway_line.division_id != division.id:
            self.add_error('railway_line', 'Selected railway line does not belong to the chosen division.')
        return cleaned

    def clean_supporting_document(self):
        return validate_document_file(
            self.cleaned_data.get('supporting_document'),
            label='Material Return Note (MRN) document',
        )


class ReturnedFaultyUpdateForm(ReturnedFaultyForm):
    """Admin edit form preserving stock buckets while allowing metadata & MRN document updates."""

    remove_supporting_document = forms.BooleanField(
        required=False,
        label='Remove current Material Return Note (MRN) document',
    )

    def __init__(self, *args, **kwargs):
        inst = kwargs.get('instance')
        super().__init__(*args, **kwargs)
        if inst and inst.pk:
            all_out = OutgoingIssue.objects.select_related('inventory_item').order_by('-issue_date')
            apply_bounded_queryset(self.fields['outgoing_issue'], all_out, is_bound=self.is_bound, initial_val=inst.outgoing_issue_id)
            all_items = InventoryItem.objects.select_related('division', 'department').order_by('inventory_id')
            apply_bounded_queryset(self.fields['inventory_item'], all_items, is_bound=self.is_bound, initial_val=inst.inventory_item_id)
            for fname in ('outgoing_issue', 'inventory_item', 'return_source', 'returned_quantity', 'division'):
                if fname in self.fields:
                    self.fields[fname].disabled = True

    def clean(self):
        cleaned = forms.ModelForm.clean(self)
        division = cleaned.get('division') or (self.instance.division if self.instance else None)
        department = cleaned.get('department')
        railway_line = cleaned.get('railway_line')
        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen division.')
        if division and railway_line and railway_line.division_id != division.id:
            self.add_error('railway_line', 'Selected railway line does not belong to the chosen division.')
        return cleaned


class ReturnRepairTransitionForm(BootstrapFormMixin, forms.Form):
    new_status = forms.ChoiceField(choices=[], label='Next Repair / Inspection Status')
    inspection_remarks = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 2}),
        required=True,
        label='Inspection / Action Remarks',
    )
    final_remarks = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 2}),
        required=False,
        label='Final Resolution Remarks',
    )

    def __init__(self, current_status: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        allowed = get_allowed_return_transitions(current_status)
        self.fields['new_status'].choices = [
            (s, ReturnedFaultyItem.RepairStatus(s).label) for s in allowed
        ]
