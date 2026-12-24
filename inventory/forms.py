from django import forms
from django.db.models import Q
from accounts.forms import BootstrapFormMixin
from .models import InventoryDeviceSerial, InventoryItem, ItemCategory
from .utils import ALLOWED_ATTACHMENT_EXTENSIONS, validate_document_file


class MultipleFileInput(forms.FileInput):
    allow_multiple_selected = True


def _validate_attachment_files(uploaded_files):
    for f in uploaded_files or []:
        validate_document_file(
            f,
            label=f'Attachment "{getattr(f, "name", "file")}"',
            allowed_exts=ALLOWED_ATTACHMENT_EXTENSIONS,
        )
    return list(uploaded_files or [])


class MultipleAttachmentField(forms.FileField):
    """Handles zero, one, or multiple uploaded attachment files cleanly in Django FileField."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault(
            'widget',
            MultipleFileInput(attrs={
                'multiple': True,
                'accept': '.pdf,.jpg,.jpeg,.png,.doc,.docx,.xls,.xlsx,.csv,.txt',
                'data-doc-preview': '1',
                'data-allowed-exts': ','.join(ALLOWED_ATTACHMENT_EXTENSIONS),
            }),
        )
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_clean = super().clean
        if not data:
            return []
        files = [single_clean(d, initial) for d in data] if isinstance(data, (list, tuple)) else [single_clean(data, initial)]
        return _validate_attachment_files(files)


class ItemCategoryForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = ItemCategory
        fields = ['name', 'code', 'description', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'e.g. MPLS Core Routers'}),
            'code': forms.TextInput(attrs={'placeholder': 'e.g. MPLS'}),
            'description': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional description of equipment types...'}),
        }

    def clean_name(self):
        name = (self.cleaned_data.get('name') or '').strip()
        if ItemCategory.objects.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(f'Category name "{name}" already exists.')
        return name

    def clean_code(self):
        code = (self.cleaned_data.get('code') or '').strip().upper()
        if ItemCategory.objects.filter(code__iexact=code).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(f'Category code "{code}" already exists.')
        return code


class InventoryItemCreateForm(BootstrapFormMixin, forms.ModelForm):
    initial_quantity = forms.IntegerField(
        min_value=0,
        initial=1,
        label='Initial Stock Quantity',
        help_text='Enter 1 for a single unit, or >1 to enter individual device serial numbers on the next step.',
    )
    attachments = MultipleAttachmentField(
        required=False,
        label='Upload Attachments',
    )

    class Meta:
        model = InventoryItem
        fields = [
            'inventory_id',
            'item_name',
            'item_description',
            'category',
            'item_type',
            'part_number',
            'serial_number',
            'device_serial_number',
            'master_serial_number',
            'manufacturer',
            'model_number',
            'unit_of_measurement',
            'initial_quantity',
            'low_stock_trigger_mode',
            'minimum_stock_level',
            'low_stock_threshold_pct',
            'railway_zone',
            'division',
            'department',
            'railway_line',
            'station_location',
            'storage_location',
            'vendor_name',
            'purchase_order_number',
            'purchase_date',
            'purchase_order_document',
            'warranty_expiry_date',
            'warranty_details',
            'warranty_invoice_document',
            'inventory_condition',
            'remarks',
        ]
        labels = {
            'division': 'Territory',
            'railway_zone': 'Section',
            'serial_number': 'Serial Number',
            'device_serial_number': 'Device Serial Number',
            'master_serial_number': 'Master Serial Number',
            'purchase_order_number': 'Purchase Order (PO)',
            'purchase_date': 'Purchase Date',
            'vendor_name': 'Vendor Name',
            'warranty_details': 'Warranty Details',
            'purchase_order_document': 'PO Document (PDF / JPG / JPEG)',
            'warranty_invoice_document': 'Warranty Invoice Document (Admin Only)',
        }
        widgets = {
            'inventory_id': forms.TextInput(attrs={'placeholder': 'Auto-generated if left blank'}),
            'item_name': forms.TextInput(attrs={'placeholder': 'e.g. Cisco ASR-9000 Line Card'}),
            'part_number': forms.TextInput(attrs={'placeholder': 'Manufacturer part / SKU'}),
            'serial_number': forms.TextInput(attrs={'placeholder': 'Required when Initial Stock = 1 for Serialized Asset'}),
            'device_serial_number': forms.TextInput(attrs={'placeholder': 'Device serial number for single unit (e.g. DEV-001)'}),
            'master_serial_number': forms.TextInput(attrs={'placeholder': 'Common lot Master Serial (e.g. MASTER-001)'}),
            'manufacturer': forms.TextInput(attrs={'placeholder': 'e.g. Cisco / Siemens / Alstom'}),
            'model_number': forms.TextInput(attrs={'placeholder': 'Model identifier'}),
            'station_location': forms.TextInput(attrs={'placeholder': 'e.g. New Delhi NOC / Panipat'}),
            'railway_zone': forms.TextInput(attrs={'placeholder': 'Section (auto-filled from territory if blank)'}),
            'vendor_name': forms.TextInput(attrs={'placeholder': 'e.g. HFCL / RailTel / Vendor Name'}),
            'purchase_order_number': forms.TextInput(attrs={'placeholder': 'e.g. PO/RCIL/2026/001'}),
            'purchase_date': forms.DateInput(attrs={'type': 'date'}),
            'item_description': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Technical specs, port count, ratings...'}),
            'remarks': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional notes...'}),
            'warranty_expiry_date': forms.DateInput(attrs={'type': 'date'}),
            'warranty_details': forms.TextInput(attrs={'placeholder': 'e.g. 3 Years OEM Onsite Warranty / AMC coverage'}),
            'purchase_order_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg', 'data-doc-preview': '1'}),
            'warranty_invoice_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg', 'data-doc-preview': '1'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['inventory_id'].required = False
        self.fields['inventory_id'].help_text = 'Leave blank to auto-generate (e.g. INV-00001).'
        self.fields['railway_zone'].required = False
        self.fields['railway_zone'].label = 'Section'
        self.fields['railway_zone'].help_text = 'Section (auto-filled from Territory if left blank).'
        self.fields['division'].label = 'Territory'
        self.fields['division'].empty_label = '-- Select Territory --'
        self.fields['category'].queryset = ItemCategory.objects.filter(is_active=True).order_by('name')
        self.fields['category'].empty_label = '-- Select Category --'
        self.fields['department'].empty_label = '-- Select Department --'
        _configure_low_stock_fields(self)

    def clean_purchase_order_document(self):
        return validate_document_file(
            self.cleaned_data.get('purchase_order_document'),
            label='PO Document',
        )

    def clean_warranty_invoice_document(self):
        return validate_document_file(
            self.cleaned_data.get('warranty_invoice_document'),
            label='Warranty Invoice document',
        )

    def clean(self):
        cleaned = super().clean()
        item_type = cleaned.get('item_type')
        serial_number = (cleaned.get('serial_number') or '').strip()
        device_serial_number = (cleaned.get('device_serial_number') or '').strip()
        cleaned['device_serial_number'] = device_serial_number
        qty = cleaned.get('initial_quantity')
        division = cleaned.get('division')
        department = cleaned.get('department')
        railway_line = cleaned.get('railway_line')
        storage_location = cleaned.get('storage_location')

        if item_type == InventoryItem.ItemType.SERIALIZED and qty is not None and qty > 1:
            # Multi-device serial numbers will be entered on the next page; do not require single serial on master form.
            self.instance.has_device_serials = True
            self.instance.initial_stock_quantity = qty
            if not cleaned.get('minimum_stock_level'):
                cleaned['minimum_stock_level'] = 0
            if serial_number:
                # If a single serial was also typed on qty > 1, verify no collision exists.
                if (
                    InventoryItem.objects.filter(serial_number__iexact=serial_number).exists()
                    or InventoryDeviceSerial.objects.filter(serial_number__iexact=serial_number).exists()
                ):
                    self.add_error('serial_number', f'Serial number "{serial_number}" already exists in Inventory.')
            if device_serial_number:
                if (
                    InventoryItem.objects.filter(device_serial_number__iexact=device_serial_number).exists()
                    or InventoryDeviceSerial.objects.filter(device_serial_number__iexact=device_serial_number).exists()
                ):
                    self.add_error('device_serial_number', f'Device Serial Number "{device_serial_number}" already exists in Inventory.')
            cleaned['serial_number'] = None
            cleaned['device_serial_number'] = ''
        elif item_type == InventoryItem.ItemType.SERIALIZED:
            if not serial_number:
                self.add_error('serial_number', 'Serial Number is required for single-unit Serialized Assets.')
            if cleaned.get('minimum_stock_level') is None:
                cleaned['minimum_stock_level'] = 0

        if serial_number and (item_type != InventoryItem.ItemType.SERIALIZED or qty is None or qty <= 1):
            if (
                InventoryItem.objects.filter(serial_number__iexact=serial_number).exists()
                or InventoryDeviceSerial.objects.filter(serial_number__iexact=serial_number).exists()
            ):
                self.add_error('serial_number', f'Serial number "{serial_number}" already exists in Inventory Master.')

        if device_serial_number and (item_type != InventoryItem.ItemType.SERIALIZED or qty is None or qty <= 1):
            if (
                InventoryItem.objects.filter(device_serial_number__iexact=device_serial_number).exists()
                or InventoryDeviceSerial.objects.filter(device_serial_number__iexact=device_serial_number).exists()
            ):
                self.add_error('device_serial_number', f'Device Serial Number "{device_serial_number}" already exists in Inventory Master.')

        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen territory.')
        if division and railway_line and railway_line.division_id != division.id:
            self.add_error('railway_line', 'Selected railway line does not belong to the chosen territory.')
        if division and storage_location and storage_location.division_id != division.id:
            self.add_error('storage_location', 'Selected storage location does not belong to the chosen territory.')
        _validate_low_stock_fields(self, cleaned)

        if self.files:
            try:
                _validate_attachment_files(self.files.getlist('attachments'))
            except forms.ValidationError as exc:
                self.add_error('attachments', exc)

        return cleaned


class InventoryItemUpdateForm(BootstrapFormMixin, forms.ModelForm):
    """Edits metadata, location, attachments & quantity safely with StockLedger audit trail."""

    quantity = forms.IntegerField(
        min_value=0,
        label='Total Quantity',
        help_text='Updates available stock safely while preserving issued/allocated stock and existing device serials.',
    )
    remove_purchase_order_document = forms.BooleanField(
        required=False,
        label='Remove current PO Document',
    )
    remove_warranty_invoice_document = forms.BooleanField(
        required=False,
        label='Remove current Warranty Invoice document',
    )
    attachments = MultipleAttachmentField(
        required=False,
        label='Upload Additional Attachments',
    )

    class Meta:
        model = InventoryItem
        fields = [
            'item_name',
            'item_description',
            'category',
            'item_type',
            'part_number',
            'serial_number',
            'device_serial_number',
            'master_serial_number',
            'manufacturer',
            'model_number',
            'unit_of_measurement',
            'low_stock_trigger_mode',
            'minimum_stock_level',
            'low_stock_threshold_pct',
            'railway_zone',
            'division',
            'department',
            'railway_line',
            'station_location',
            'storage_location',
            'vendor_name',
            'purchase_order_number',
            'purchase_date',
            'purchase_order_document',
            'warranty_expiry_date',
            'warranty_details',
            'warranty_invoice_document',
            'inventory_condition',
            'remarks',
        ]
        labels = {
            'division': 'Territory',
            'railway_zone': 'Section',
            'serial_number': 'Serial Number',
            'device_serial_number': 'Device Serial Number',
            'master_serial_number': 'Master Serial Number',
            'purchase_order_number': 'Purchase Order (PO)',
            'purchase_date': 'Purchase Date',
            'vendor_name': 'Vendor Name',
            'warranty_details': 'Warranty Details',
            'purchase_order_document': 'Replace PO Document (PDF / JPG / JPEG)',
            'warranty_invoice_document': 'Replace Warranty Invoice Document (Admin Only)',
        }
        widgets = {
            'item_description': forms.Textarea(attrs={'rows': 2}),
            'remarks': forms.Textarea(attrs={'rows': 2}),
            'device_serial_number': forms.TextInput(attrs={'placeholder': 'Device serial number for single unit (e.g. DEV-001)'}),
            'master_serial_number': forms.TextInput(attrs={'placeholder': 'Common lot Master Serial (e.g. MASTER-001)'}),
            'vendor_name': forms.TextInput(attrs={'placeholder': 'Vendor / Supplier Name'}),
            'purchase_order_number': forms.TextInput(attrs={'placeholder': 'Purchase Order (PO) reference'}),
            'purchase_date': forms.DateInput(attrs={'type': 'date'}),
            'warranty_expiry_date': forms.DateInput(attrs={'type': 'date'}),
            'warranty_details': forms.TextInput(attrs={'placeholder': 'e.g. 3 Years OEM Onsite Warranty / AMC coverage'}),
            'purchase_order_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg', 'data-doc-preview': '1'}),
            'warranty_invoice_document': forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg', 'data-doc-preview': '1'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['division'].label = 'Territory'
        self.fields['railway_zone'].label = 'Section'
        cat_qs = ItemCategory.objects.filter(is_active=True)
        if self.instance and self.instance.pk:
            if self.instance.category_id:
                cat_qs = ItemCategory.objects.filter(Q(is_active=True) | Q(pk=self.instance.category_id))
            if not self.is_bound:
                self.fields['quantity'].initial = self.instance.total_quantity
        self.fields['category'].queryset = cat_qs.order_by('name')
        _configure_low_stock_fields(self)

    def clean_purchase_order_document(self):
        return validate_document_file(
            self.cleaned_data.get('purchase_order_document'),
            label='PO Document',
        )

    def clean_warranty_invoice_document(self):
        return validate_document_file(
            self.cleaned_data.get('warranty_invoice_document'),
            label='Warranty Invoice document',
        )

    def clean(self):
        cleaned = super().clean()
        item_type = cleaned.get('item_type')
        serial_number = (cleaned.get('serial_number') or '').strip()
        device_serial_number = (cleaned.get('device_serial_number') or '').strip()
        cleaned['device_serial_number'] = device_serial_number
        qty = cleaned.get('quantity')
        allocated = 0
        if self.instance and self.instance.pk:
            allocated = (
                self.instance.issued_quantity
                + self.instance.returned_inspection_quantity
                + self.instance.faulty_quantity
                + self.instance.under_repair_quantity
                + self.instance.in_transit_quantity
            )
            if qty is not None and qty < allocated:
                self.add_error(
                    'quantity',
                    f'Cannot reduce Total Quantity below {allocated} because {allocated} unit(s) are currently issued, in inspection, faulty, under repair, or in transit.',
                )
        will_use_multi_serials = bool(
            (self.instance and self.instance.pk and self.instance.has_device_serials)
            or (item_type == InventoryItem.ItemType.SERIALIZED and qty is not None and qty > 1)
        )
        if item_type == InventoryItem.ItemType.SERIALIZED and not will_use_multi_serials and not serial_number:
            self.add_error('serial_number', 'Serial Number is required for Serialized Assets.')
        if serial_number:
            qs = InventoryItem.objects.filter(serial_number__iexact=serial_number).exclude(pk=self.instance.pk)
            if qs.exists() or InventoryDeviceSerial.objects.filter(serial_number__iexact=serial_number).exclude(inventory_item_id=self.instance.pk).exists():
                self.add_error('serial_number', f'Serial number "{serial_number}" already exists.')
        if device_serial_number:
            qs_dsn = InventoryItem.objects.filter(device_serial_number__iexact=device_serial_number).exclude(pk=self.instance.pk)
            if qs_dsn.exists() or InventoryDeviceSerial.objects.filter(device_serial_number__iexact=device_serial_number).exclude(inventory_item_id=self.instance.pk).exists():
                self.add_error('device_serial_number', f'Device Serial Number "{device_serial_number}" already exists.')
        division = cleaned.get('division')
        department = cleaned.get('department')
        railway_line = cleaned.get('railway_line')
        storage_location = cleaned.get('storage_location')
        if self.instance and self.instance.pk:
            has_tx = (
                self.instance.outgoing_issues.exists()
                or self.instance.inward_receipts.exists()
                or self.instance.return_records.exists()
                or self.instance.outgoing_transfers.exists()
                or self.instance.incoming_transfers.exists()
            )
            if has_tx and division and division.id != self.instance.division_id:
                self.add_error('division', 'Cannot change territory directly while transactions exist; use Inter-Division Transfer.')
            if has_tx and item_type and item_type != self.instance.item_type:
                self.add_error('item_type', 'Cannot change item type after operational transactions have been recorded.')
        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen territory.')
        if division and railway_line and railway_line.division_id != division.id:
            self.add_error('railway_line', 'Selected railway line does not belong to the chosen territory.')
        if division and storage_location and storage_location.division_id != division.id:
            self.add_error('storage_location', 'Selected storage location does not belong to the chosen territory.')
        _validate_low_stock_fields(self, cleaned)
        if self.files:
            try:
                _validate_attachment_files(self.files.getlist('attachments'))
            except forms.ValidationError as exc:
                self.add_error('attachments', exc)
        _validate_low_stock_fields(self, cleaned)
        return cleaned


def _configure_low_stock_fields(form):
    from accounts.models import SystemSetting

    sys_cfg = SystemSetting.get_solo()
    if sys_cfg.enable_percentage_low_stock:
        default_label = f'Default Auto (<= {sys_cfg.low_stock_percentage_threshold}% of Stock)'
    else:
        default_label = 'Default Auto % (Disabled in Settings)'

    mode_field = form.fields.get('low_stock_trigger_mode')
    if mode_field:
        mode_field.required = False
        mode_field.choices = [
            (InventoryItem.LowStockTriggerMode.DEFAULT_PERCENT, default_label),
            (InventoryItem.LowStockTriggerMode.CUSTOM_QTY, 'Custom Quantity (Min Units)'),
            (InventoryItem.LowStockTriggerMode.CUSTOM_PERCENT, 'Custom Percentage (%)'),
            (InventoryItem.LowStockTriggerMode.DISABLED, 'Disabled (No Low-Stock Alert)'),
        ]
    min_field = form.fields.get('minimum_stock_level')
    if min_field:
        min_field.required = False
        min_field.label = 'Custom Low-Stock Quantity'
        min_field.widget.attrs.setdefault('min', 0)
        min_field.widget.attrs.setdefault('placeholder', 'e.g. 10 units')
    pct_field = form.fields.get('low_stock_threshold_pct')
    if pct_field:
        pct_field.required = False
        pct_field.label = 'Custom Low-Stock Trigger (%)'
        pct_field.widget.attrs.update({'min': 1, 'max': 99, 'placeholder': 'e.g. 30'})


def _validate_low_stock_fields(form, cleaned):
    mode = cleaned.get('low_stock_trigger_mode')
    if not mode:
        if form.instance and form.instance.pk and form.instance.low_stock_trigger_mode:
            mode = form.instance.low_stock_trigger_mode
        else:
            mode = InventoryItem.LowStockTriggerMode.DEFAULT_PERCENT
        cleaned['low_stock_trigger_mode'] = mode

    if cleaned.get('minimum_stock_level') is None:
        cleaned['minimum_stock_level'] = getattr(form.instance, 'minimum_stock_level', 0) or 0

    if mode == InventoryItem.LowStockTriggerMode.CUSTOM_QTY:
        if cleaned['minimum_stock_level'] < 1:
            form.add_error('minimum_stock_level', 'Enter a custom minimum quantity of at least 1.')
    elif mode == InventoryItem.LowStockTriggerMode.CUSTOM_PERCENT:
        pct = cleaned.get('low_stock_threshold_pct')
        if pct is None:
            form.add_error('low_stock_threshold_pct', 'Enter a custom percentage between 1 and 99.')


class DeviceSerialEntryForm(BootstrapFormMixin, forms.Form):
    """Dynamically builds common Master Serial Number + N unique (Device Serial Number, Serial Number) pairs."""

    master_serial_number = forms.CharField(
        max_length=120,
        required=False,
        label='Master Serial Number (Common for Entire Lot)',
        widget=forms.TextInput(attrs={
            'placeholder': 'e.g. MASTER-001 (shared lot serial across all units)',
            'autocomplete': 'off',
            'id': 'id_master_serial_number',
        }),
    )

    def __init__(self, *args, count: int = 0, item: InventoryItem | None = None, **kwargs):
        self.serial_count = max(0, int(count))
        self.item = item
        super().__init__(*args, **kwargs)
        existing_rows = []
        if item is not None and not self.is_bound:
            self.fields['master_serial_number'].initial = item.master_serial_number or ''
            existing_rows = list(
                item.device_serials.order_by('unit_index', 'id').values_list('device_serial_number', 'serial_number')
            )
        for idx in range(1, self.serial_count + 1):
            dev_field_name = f'device_serial_{idx}'
            field_name = f'serial_{idx}'
            init_dev_val, init_val = existing_rows[idx - 1] if idx - 1 < len(existing_rows) else ('', '')
            self.fields[dev_field_name] = forms.CharField(
                max_length=120,
                required=False,
                initial=init_dev_val or '',
                label=f'Device Serial Number {idx}',
                widget=forms.TextInput(attrs={
                    'placeholder': f'Enter unique device serial for unit #{idx}',
                    'autocomplete': 'off',
                    'data-device-serial-entry': '1',
                    'required': 'required',
                }),
            )
            self.fields[dev_field_name].widget.attrs['class'] = 'form-control'

            self.fields[field_name] = forms.CharField(
                max_length=120,
                required=True,
                initial=init_val or '',
                label=f'Serial Number {idx}',
                widget=forms.TextInput(attrs={
                    'placeholder': f'Enter unique serial number for unit #{idx}',
                    'autocomplete': 'off',
                    'data-serial-entry': '1',
                    'required': 'required',
                }),
            )
            self.fields[field_name].widget.attrs['class'] = 'form-control'

    def clean(self):
        cleaned = super().clean()
        cleaned['master_serial_number'] = (cleaned.get('master_serial_number') or '').strip()
        device_fields_submitted = any(
            f'device_serial_{idx}' in self.data for idx in range(1, self.serial_count + 1)
        )

        seen_sn_lower: dict[str, int] = {}
        seen_dsn_lower: dict[str, int] = {}
        submitted_sn: list[tuple[int, str, str]] = []
        submitted_dsn: list[tuple[int, str, str]] = []

        for idx in range(1, self.serial_count + 1):
            d_fname = f'device_serial_{idx}'
            d_val = (cleaned.get(d_fname) or '').strip()
            cleaned[d_fname] = d_val
            if device_fields_submitted and not d_val:
                self.add_error(d_fname, f'Device Serial Number {idx} is required.')
            elif d_val:
                d_key = d_val.lower()
                if d_key in seen_dsn_lower:
                    first_idx = seen_dsn_lower[d_key]
                    self.add_error(d_fname, f'Duplicate device serial "{d_val}" (already entered in row {first_idx}).')
                else:
                    seen_dsn_lower[d_key] = idx
                    submitted_dsn.append((idx, d_fname, d_val))

            fname = f'serial_{idx}'
            val = (cleaned.get(fname) or '').strip()
            cleaned[fname] = val
            if not val:
                self.add_error(fname, f'Serial Number {idx} is required.')
                continue
            key = val.lower()
            if key in seen_sn_lower:
                first_idx = seen_sn_lower[key]
                self.add_error(fname, f'Duplicate serial number "{val}" (already entered in row {first_idx}).')
            else:
                seen_sn_lower[key] = idx
                submitted_sn.append((idx, fname, val))

        item_pk = self.item.pk if self.item else None

        if submitted_sn:
            q_master = Q()
            for _, _, v in submitted_sn:
                q_master |= Q(serial_number__iexact=v)

            existing_master = set(
                s.lower()
                for s in InventoryItem.objects.filter(q_master)
                .exclude(pk=item_pk)
                .values_list('serial_number', flat=True)
                if s
            )
            existing_devices = set(
                s.lower()
                for s in InventoryDeviceSerial.objects.filter(q_master)
                .exclude(inventory_item_id=item_pk)
                .values_list('serial_number', flat=True)
                if s
            )
            taken = existing_master | existing_devices
            for _, fname, val in submitted_sn:
                if val.lower() in taken:
                    self.add_error(fname, f'Serial number "{val}" is already registered in Inventory.')

        if submitted_dsn:
            q_dsn = Q()
            for _, _, v in submitted_dsn:
                q_dsn |= Q(device_serial_number__iexact=v)

            existing_master_dsn = set(
                s.lower()
                for s in InventoryItem.objects.filter(q_dsn)
                .exclude(pk=item_pk)
                .values_list('device_serial_number', flat=True)
                if s
            )
            existing_device_dsn = set(
                s.lower()
                for s in InventoryDeviceSerial.objects.filter(q_dsn)
                .exclude(inventory_item_id=item_pk)
                .values_list('device_serial_number', flat=True)
                if s
            )
            taken_dsn = existing_master_dsn | existing_device_dsn
            for _, fname, val in submitted_dsn:
                if val.lower() in taken_dsn:
                    self.add_error(fname, f'Device Serial Number "{val}" is already registered in Inventory.')

        return cleaned

    def get_ordered_serials(self) -> list[str]:
        return [(self.cleaned_data.get(f'serial_{idx}') or '').strip() for idx in range(1, self.serial_count + 1)]

    def get_ordered_device_serials(self) -> list[str]:
        return [(self.cleaned_data.get(f'device_serial_{idx}') or '').strip() for idx in range(1, self.serial_count + 1)]


class WarrantyInvoiceForm(BootstrapFormMixin, forms.ModelForm):
    """Admin-only form to upload or replace the Warranty Invoice document on an InventoryItem."""

    class Meta:
        model = InventoryItem
        fields = ['warranty_invoice_document']
        labels = {
            'warranty_invoice_document': 'Warranty Invoice Document (PDF, JPG, JPEG)',
        }
        widgets = {
            'warranty_invoice_document': forms.FileInput(attrs={
                'accept': '.pdf,.jpg,.jpeg',
                'data-doc-preview': '1',
                'required': 'required',
            }),
        }

    def clean_warranty_invoice_document(self):
        doc = self.cleaned_data.get('warranty_invoice_document')
        if not doc:
            raise forms.ValidationError('Please choose a Warranty Invoice file (PDF, JPG, or JPEG) to upload.')
        return validate_document_file(doc, label='Warranty Invoice document')


class StockAdjustmentForm(BootstrapFormMixin, forms.Form):
    ADJUSTMENT_TYPE = [
        ('ADD', 'Increase Available Stock (+)'),
        ('DEDUCT', 'Decrease Available Stock (-)'),
    ]
    adjustment_type = forms.ChoiceField(choices=ADJUSTMENT_TYPE)
    quantity = forms.IntegerField(min_value=1)
    remarks = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), required=True)
