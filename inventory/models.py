from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import ExpressionWrapper, F, IntegerField, Q
from django.db.models.functions import Greatest, Lower
from divisions.models import Division
from departments.models import Department
from railway_lines.models import RailwayLine, StorageLocation
from .utils import generate_sequence_code, sync_sequence_counter_if_manual


class SequenceCounter(models.Model):
    """Atomic sequence state for O(1), concurrency-safe human-readable ID generation."""

    sequence_key = models.CharField(max_length=100, unique=True)
    last_value = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sequence_key']

    def __str__(self):
        return f"{self.sequence_key} -> {self.last_value}"


class ItemCategory(models.Model):
    """Category for network & railway inventory (MPLS Routers, Signaling, OFC, Power, etc.)."""

    name = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=30, unique=True, db_index=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Item Categories'
        constraints = [
            models.UniqueConstraint(Lower('name'), name='uniq_itemcat_name_ci'),
            models.UniqueConstraint(Lower('code'), name='uniq_itemcat_code_ci'),
        ]

    def clean(self):
        if self.name:
            self.name = self.name.strip()
            if ItemCategory.objects.filter(name__iexact=self.name).exclude(pk=self.pk).exists():
                raise ValidationError({'name': f'Category "{self.name}" already exists.'})
        if self.code:
            self.code = self.code.strip().upper()
            if ItemCategory.objects.filter(code__iexact=self.code).exclude(pk=self.pk).exists():
                raise ValidationError({'code': f'Category code "{self.code}" already exists.'})

    def save(self, *args, **kwargs):
        if self.name:
            self.name = self.name.strip()
        if self.code:
            self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code})"


class InventoryItem(models.Model):
    """Master record for serialized assets and consumable railway stock."""

    class ItemType(models.TextChoices):
        SERIALIZED = 'SERIALIZED', 'Serialized Asset'
        CONSUMABLE = 'CONSUMABLE', 'Consumable Stock'

    class Condition(models.TextChoices):
        NEW = 'NEW', 'New'
        GOOD = 'GOOD', 'Good / Operational'
        FAIR = 'FAIR', 'Fair / Used'
        FAULTY = 'FAULTY', 'Faulty'
        DAMAGED = 'DAMAGED', 'Physically Damaged'
        UNDER_REPAIR = 'UNDER_REPAIR', 'Under Repair'
        EXPIRED = 'EXPIRED', 'Expired'
        BEYOND_REPAIR = 'BEYOND_REPAIR', 'Beyond Repair'

    class Status(models.TextChoices):
        AVAILABLE = 'AVAILABLE', 'Available'
        ISSUED = 'ISSUED', 'Issued / In Use'
        LOW_STOCK = 'LOW_STOCK', 'Low Stock'
        OUT_OF_STOCK = 'OUT_OF_STOCK', 'Out of Stock'
        RETURNED_INSPECTION = 'RETURNED_INSPECTION', 'Returned (Inspection)'
        FAULTY = 'FAULTY', 'Faulty'
        UNDER_REPAIR = 'UNDER_REPAIR', 'Under Repair'
        IN_TRANSIT = 'IN_TRANSIT', 'In Transit'
        SCRAPPED = 'SCRAPPED', 'Scrapped'

    inventory_id = models.CharField(max_length=40, unique=True, db_index=True, blank=True)
    item_name = models.CharField(max_length=200, db_index=True)
    item_description = models.TextField(blank=True)
    category = models.ForeignKey(ItemCategory, on_delete=models.PROTECT, related_name='items')
    item_type = models.CharField(max_length=20, choices=ItemType.choices, default=ItemType.CONSUMABLE, db_index=True)
    part_number = models.CharField(max_length=100, blank=True, db_index=True)
    serial_number = models.CharField(max_length=120, unique=True, null=True, blank=True, db_index=True)
    device_serial_number = models.CharField(
        max_length=120,
        blank=True,
        db_index=True,
        verbose_name='Device Serial Number',
    )
    master_serial_number = models.CharField(
        max_length=120,
        blank=True,
        db_index=True,
        verbose_name='Master Serial Number',
    )
    manufacturer = models.CharField(max_length=150, blank=True)
    model_number = models.CharField(max_length=120, blank=True)
    unit_of_measurement = models.CharField(max_length=30, default='Nos')

    # Multi-bucket quantity tracking (Section 16)
    initial_stock_quantity = models.PositiveIntegerField(default=0, verbose_name='Initial Stock Quantity')
    has_device_serials = models.BooleanField(
        default=False,
        help_text='True when multiple unit serial numbers are tracked via InventoryDeviceSerial.',
    )
    total_quantity = models.PositiveIntegerField(default=0)
    available_quantity = models.PositiveIntegerField(default=0)
    issued_quantity = models.PositiveIntegerField(default=0)
    returned_inspection_quantity = models.PositiveIntegerField(default=0)
    faulty_quantity = models.PositiveIntegerField(default=0)
    under_repair_quantity = models.PositiveIntegerField(default=0)
    in_transit_quantity = models.PositiveIntegerField(default=0)
    scrapped_quantity = models.PositiveIntegerField(default=0)

    # Ownership & physical location
    railway_zone = models.CharField(max_length=100, blank=True)
    division = models.ForeignKey(Division, on_delete=models.PROTECT, related_name='inventory_items')
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name='inventory_items')
    railway_line = models.ForeignKey(
        RailwayLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_items',
    )
    station_location = models.CharField(max_length=180, blank=True, verbose_name='Station / Location')
    storage_location = models.ForeignKey(
        StorageLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_items',
    )

    class LowStockTriggerMode(models.TextChoices):
        DEFAULT_PERCENT = 'DEFAULT_PERCENT', 'Default Auto % (System Setting)'
        CUSTOM_QTY = 'CUSTOM_QTY', 'Custom Quantity (Min Units)'
        CUSTOM_PERCENT = 'CUSTOM_PERCENT', 'Custom Percentage (%)'
        DISABLED = 'DISABLED', 'Disabled (No Low-Stock Alert)'

    minimum_stock_level = models.PositiveIntegerField(default=5)
    low_stock_trigger_mode = models.CharField(
        max_length=20,
        choices=LowStockTriggerMode.choices,
        default=LowStockTriggerMode.DEFAULT_PERCENT,
        db_index=True,
        verbose_name='Low-Stock Trigger Mode',
    )
    low_stock_threshold_pct = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(99)],
        verbose_name='Custom Low-Stock Trigger (%)',
    )
    vendor_name = models.CharField(max_length=180, blank=True, verbose_name='Vendor Name')
    purchase_order_number = models.CharField(
        max_length=100,
        blank=True,
        db_index=True,
        verbose_name='Purchase Order (PO)',
    )
    purchase_order_document = models.FileField(
        upload_to='inventory_po_docs/',
        null=True,
        blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg'])],
        verbose_name='PO Document',
    )
    warranty_invoice_document = models.FileField(
        upload_to='inventory_warranty_docs/',
        null=True,
        blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg'])],
        verbose_name='Warranty Invoice Document',
    )
    warranty_invoice_uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_warranty_invoices',
    )
    warranty_invoice_uploaded_at = models.DateTimeField(null=True, blank=True)
    purchase_date = models.DateField(null=True, blank=True)
    warranty_expiry_date = models.DateField(null=True, blank=True, verbose_name='Warranty / Expiry Date')
    warranty_details = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Warranty Details',
    )
    inventory_condition = models.CharField(
        max_length=20,
        choices=Condition.choices,
        default=Condition.NEW,
    )
    inventory_status = models.CharField(
        max_length=25,
        choices=Status.choices,
        default=Status.AVAILABLE,
        db_index=True,
    )
    remarks = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_inventory_items',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at', 'inventory_id']
        indexes = [
            models.Index(fields=['division', 'department']),
            models.Index(fields=['category', 'inventory_status']),
            models.Index(fields=['item_type', 'available_quantity']),
            models.Index(fields=['-updated_at', 'inventory_id'], name='inv_updated_id_idx'),
            models.Index(fields=['division', 'inventory_status'], name='inv_div_status_idx'),
            models.Index(
                fields=['item_type', 'minimum_stock_level', 'available_quantity'],
                name='inv_low_stock_idx',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                Lower('serial_number'),
                condition=Q(serial_number__isnull=False),
                name='uniq_inventory_serial_ci',
            ),
            models.UniqueConstraint(
                Lower('device_serial_number'),
                condition=~Q(device_serial_number=''),
                name='uniq_inventory_devserial_ci',
            ),
            models.CheckConstraint(
                condition=Q(
                    total_quantity=(
                        F('available_quantity')
                        + F('issued_quantity')
                        + F('returned_inspection_quantity')
                        + F('faulty_quantity')
                        + F('under_repair_quantity')
                        + F('in_transit_quantity')
                    )
                ),
                name='chk_inv_total_equals_buckets',
            ),
            models.CheckConstraint(
                condition=(
                    Q(item_type='CONSUMABLE')
                    | Q(has_device_serials=True)
                    | (
                        Q(serial_number__isnull=False)
                        & ~Q(serial_number='')
                        & Q(total_quantity__lte=1)
                        & Q(scrapped_quantity__lte=1)
                        & (Q(total_quantity=0) | Q(scrapped_quantity=0))
                    )
                ),
                name='chk_inv_serialized_rules',
            ),
        ]

    def clean(self):
        if self.serial_number is not None:
            cleaned_sn = self.serial_number.strip()
            self.serial_number = cleaned_sn if cleaned_sn else None

        if self.item_type == self.ItemType.SERIALIZED and not self.has_device_serials:
            if not self.serial_number:
                raise ValidationError({'serial_number': 'Serial number is mandatory for serialized inventory items.'})
            if self.computed_active_total + self.scrapped_quantity > 1:
                raise ValidationError('Serialized inventory items can only track a single unit (quantity 1).')

        if self.serial_number and InventoryDeviceSerial.objects.filter(
            serial_number__iexact=self.serial_number
        ).exclude(inventory_item_id=self.pk).exists():
            raise ValidationError({'serial_number': f'Serial number "{self.serial_number}" is already registered on a device unit.'})

        if self.department_id and self.division_id and self.department.division_id != self.division_id:
            raise ValidationError({'department': 'Selected department does not belong to the chosen division.'})

        if self.railway_line_id and self.division_id and self.railway_line.division_id != self.division_id:
            raise ValidationError({'railway_line': 'Selected railway line does not belong to the chosen division.'})

        if self.storage_location_id and self.division_id and self.storage_location.division_id != self.division_id:
            raise ValidationError({'storage_location': 'Selected storage location does not belong to the chosen division.'})

        self.sync_totals_and_status()

    @property
    def computed_active_total(self) -> int:
        return (
            self.available_quantity
            + self.issued_quantity
            + self.returned_inspection_quantity
            + self.faulty_quantity
            + self.under_repair_quantity
            + self.in_transit_quantity
        )

    @property
    def is_low_stock(self) -> bool:
        if self.inventory_status == self.Status.SCRAPPED or self.available_quantity <= 0:
            return False
        if self.item_type == self.ItemType.SERIALIZED and not self.has_device_serials:
            return False
        mode = self.low_stock_trigger_mode or self.LowStockTriggerMode.DEFAULT_PERCENT
        if mode == self.LowStockTriggerMode.DISABLED:
            return False
        if mode == self.LowStockTriggerMode.CUSTOM_QTY:
            return self.minimum_stock_level > 0 and self.available_quantity <= self.minimum_stock_level
        denom = max(self.initial_stock_quantity, self.total_quantity)
        if denom <= 0:
            return False
        if mode == self.LowStockTriggerMode.CUSTOM_PERCENT:
            pct_limit = self.low_stock_threshold_pct
            if not pct_limit:
                return False
            return (self.available_quantity * 100) <= (denom * int(pct_limit))
        from accounts.models import SystemSetting

        sys_cfg = SystemSetting.get_solo()
        if not sys_cfg.enable_percentage_low_stock:
            return False
        default_pct = int(sys_cfg.low_stock_percentage_threshold or 50)
        return (self.available_quantity * 100) <= (denom * default_pct)

    @property
    def low_stock_rule_display(self) -> str:
        if self.item_type == self.ItemType.SERIALIZED and not self.has_device_serials:
            return 'Not applicable (Single-unit asset)'
        mode = self.low_stock_trigger_mode or self.LowStockTriggerMode.DEFAULT_PERCENT
        if mode == self.LowStockTriggerMode.DISABLED:
            return 'Disabled'
        if mode == self.LowStockTriggerMode.CUSTOM_QTY:
            return f'Custom <= {self.minimum_stock_level} {self.unit_of_measurement}'
        if mode == self.LowStockTriggerMode.CUSTOM_PERCENT:
            return f'Custom <= {self.low_stock_threshold_pct or 50}%'
        from accounts.models import SystemSetting

        sys_cfg = SystemSetting.get_solo()
        if not sys_cfg.enable_percentage_low_stock:
            return 'Default Auto % (Disabled in Settings)'
        return f'Default Auto <= {sys_cfg.low_stock_percentage_threshold}%'

    @classmethod
    def low_stock_queryset(cls, base_qs=None):
        """Return active items matching their effective low-stock trigger (50% default, custom %, or custom qty)."""
        from accounts.models import SystemSetting

        sys_cfg = SystemSetting.get_solo()
        qs = (base_qs if base_qs is not None else cls.objects.all()).filter(
            available_quantity__gt=0
        ).exclude(
            inventory_status=cls.Status.SCRAPPED
        ).exclude(
            item_type=cls.ItemType.SERIALIZED,
            has_device_serials=False,
        ).annotate(
            _stock_denom=Greatest(F('initial_stock_quantity'), F('total_quantity')),
            _avail_x100=ExpressionWrapper(F('available_quantity') * 100, output_field=IntegerField()),
        )

        cond = Q(
            low_stock_trigger_mode=cls.LowStockTriggerMode.CUSTOM_QTY,
            minimum_stock_level__gt=0,
            available_quantity__lte=F('minimum_stock_level'),
        ) | Q(
            low_stock_trigger_mode=cls.LowStockTriggerMode.CUSTOM_PERCENT,
            low_stock_threshold_pct__isnull=False,
            _stock_denom__gt=0,
            _avail_x100__lte=ExpressionWrapper(
                F('_stock_denom') * F('low_stock_threshold_pct'),
                output_field=IntegerField(),
            ),
        )
        if sys_cfg.enable_percentage_low_stock:
            default_pct = int(sys_cfg.low_stock_percentage_threshold or 50)
            cond |= Q(
                low_stock_trigger_mode=cls.LowStockTriggerMode.DEFAULT_PERCENT,
                _stock_denom__gt=0,
                _avail_x100__lte=ExpressionWrapper(
                    F('_stock_denom') * default_pct,
                    output_field=IntegerField(),
                ),
            )
        return qs.filter(cond)

    @classmethod
    def sync_all_low_stock_statuses(cls) -> int:
        """Re-evaluate inventory_status for all active items after global low-stock settings change."""
        to_update = []
        qs = cls.objects.exclude(inventory_status=cls.Status.SCRAPPED).exclude(
            item_type=cls.ItemType.SERIALIZED,
            has_device_serials=False,
        )
        for item in qs.iterator(chunk_size=500):
            old_status = item.inventory_status
            item.sync_totals_and_status()
            if item.inventory_status != old_status:
                to_update.append(item)
        if to_update:
            cls.objects.bulk_update(to_update, ['inventory_status'], batch_size=500)
        return len(to_update)

    @property
    def stock_availability_pct(self) -> int:
        denom = max(self.initial_stock_quantity, self.total_quantity)
        if denom <= 0:
            return 0
        pct = round((self.available_quantity / denom) * 100)
        return max(0, min(100, pct))

    @property
    def stock_availability_color(self) -> str:
        pct = self.stock_availability_pct
        if pct >= 70:
            return 'green'
        if pct >= 30:
            return 'orange'
        return 'red'

    @property
    def stock_availability_label(self) -> str:
        return f'{self.stock_availability_color.title()} – {self.stock_availability_pct}%'

    @property
    def expected_device_serial_count(self) -> int:
        if self.item_type != self.ItemType.SERIALIZED or not self.has_device_serials:
            return 0
        owned_units = self.total_quantity + self.scrapped_quantity
        existing_cnt = self.device_serials.count() if self.pk else 0
        return max(owned_units, existing_cnt)

    def sync_totals_and_status(self):
        """Recomputes total_quantity from active buckets and synchronizes inventory_status."""
        self.total_quantity = self.computed_active_total
        if self.total_quantity == 0 and self.scrapped_quantity > 0:
            self.inventory_status = self.Status.SCRAPPED
            self.inventory_condition = self.Condition.BEYOND_REPAIR
        elif self.item_type == self.ItemType.SERIALIZED and self.total_quantity == 1:
            if self.available_quantity == 1:
                self.inventory_status = self.Status.AVAILABLE
            elif self.issued_quantity == 1:
                self.inventory_status = self.Status.ISSUED
            elif self.in_transit_quantity == 1:
                self.inventory_status = self.Status.IN_TRANSIT
            elif self.under_repair_quantity == 1:
                self.inventory_status = self.Status.UNDER_REPAIR
            elif self.faulty_quantity == 1:
                self.inventory_status = self.Status.FAULTY
            elif self.returned_inspection_quantity == 1:
                self.inventory_status = self.Status.RETURNED_INSPECTION
        else:
            if self.available_quantity > 0:
                if self.is_low_stock:
                    self.inventory_status = self.Status.LOW_STOCK
                else:
                    self.inventory_status = self.Status.AVAILABLE
            elif self.issued_quantity > 0:
                self.inventory_status = self.Status.ISSUED
            elif self.in_transit_quantity > 0:
                self.inventory_status = self.Status.IN_TRANSIT
            elif self.under_repair_quantity > 0:
                self.inventory_status = self.Status.UNDER_REPAIR
            elif self.faulty_quantity > 0:
                self.inventory_status = self.Status.FAULTY
            elif self.returned_inspection_quantity > 0:
                self.inventory_status = self.Status.RETURNED_INSPECTION
            else:
                self.inventory_status = self.Status.OUT_OF_STOCK

    def save(self, *args, **kwargs):
        if self.serial_number is not None:
            cleaned = self.serial_number.strip()
            self.serial_number = cleaned if cleaned else None
        manual_id = bool(self.inventory_id)
        if not self.inventory_id:
            self.inventory_id = generate_sequence_code(InventoryItem, 'inventory_id', 'INV', width=5)
        if not self.railway_zone and self.division_id:
            self.railway_zone = self.division.railway_zone
        if self._state.adding and self.initial_stock_quantity == 0 and self.available_quantity > 0:
            self.initial_stock_quantity = self.available_quantity
        self.sync_totals_and_status()
        super().save(*args, **kwargs)
        if manual_id:
            sync_sequence_counter_if_manual(InventoryItem, 'inventory_id', 'INV', self.inventory_id)

    def __str__(self):
        sn = f" [SN: {self.serial_number}]" if self.serial_number else ""
        return f"{self.inventory_id} - {self.item_name}{sn}"


class InventoryDeviceSerial(models.Model):
    """Stores individual unique device serial numbers linked to a multi-unit InventoryItem."""

    class UnitStatus(models.TextChoices):
        AVAILABLE = 'AVAILABLE', 'Available'
        ISSUED = 'ISSUED', 'Issued'
        RETURNED_INSPECTION = 'RETURNED_INSPECTION', 'Returned (Inspection)'
        FAULTY = 'FAULTY', 'Faulty'
        UNDER_REPAIR = 'UNDER_REPAIR', 'Under Repair'
        IN_TRANSIT = 'IN_TRANSIT', 'In Transit'
        SCRAPPED = 'SCRAPPED', 'Scrapped'

    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.CASCADE,
        related_name='device_serials',
    )
    unit_index = models.PositiveIntegerField(default=1)
    serial_number = models.CharField(max_length=120, db_index=True)
    device_serial_number = models.CharField(
        max_length=120,
        blank=True,
        db_index=True,
        verbose_name='Device Serial Number',
    )
    status = models.CharField(
        max_length=25,
        choices=UnitStatus.choices,
        default=UnitStatus.AVAILABLE,
        db_index=True,
    )
    assigned_issue = models.ForeignKey(
        'outgoing.OutgoingIssue',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_device_serials',
    )
    active_return = models.ForeignKey(
        'returns.ReturnedFaultyItem',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='returned_device_serials',
    )
    active_transfer = models.ForeignKey(
        'transfers.InterDivisionTransfer',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='device_serials',
    )
    source_inward_receipt = models.ForeignKey(
        'inward.InwardReceipt',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='registered_device_serials',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_device_serials',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['unit_index', 'id']
        indexes = [
            models.Index(fields=['inventory_item', 'unit_index'], name='devsn_item_idx'),
            models.Index(fields=['inventory_item', 'status'], name='devsn_item_status_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                Lower('serial_number'),
                name='uniq_device_serial_ci',
            ),
            models.UniqueConstraint(
                Lower('device_serial_number'),
                condition=~Q(device_serial_number=''),
                name='uniq_device_devserial_ci',
            ),
        ]

    def clean(self):
        if self.serial_number:
            self.serial_number = self.serial_number.strip()
        if self.device_serial_number:
            self.device_serial_number = self.device_serial_number.strip()
        if not self.serial_number:
            raise ValidationError({'serial_number': 'Serial number cannot be empty.'})
        if InventoryItem.objects.filter(serial_number__iexact=self.serial_number).exclude(pk=self.inventory_item_id).exists():
            raise ValidationError({'serial_number': f'Serial number "{self.serial_number}" already exists on an inventory item.'})
        if self.device_serial_number and InventoryItem.objects.filter(
            device_serial_number__iexact=self.device_serial_number
        ).exclude(pk=self.inventory_item_id).exists():
            raise ValidationError({'device_serial_number': f'Device serial number "{self.device_serial_number}" already exists on an inventory item.'})

    def save(self, *args, **kwargs):
        if self.serial_number:
            self.serial_number = self.serial_number.strip()
        if self.device_serial_number:
            self.device_serial_number = self.device_serial_number.strip()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.inventory_item.inventory_id} Unit #{self.unit_index}: {self.serial_number}"


class InventoryAttachment(models.Model):
    """Stores additional supporting files/documents uploaded for an InventoryItem."""

    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.CASCADE,
        related_name='attachments',
    )
    file = models.FileField(
        upload_to='inventory_attachments/',
        validators=[
            FileExtensionValidator(
                ['pdf', 'jpg', 'jpeg', 'png', 'doc', 'docx', 'xls', 'xlsx', 'csv', 'txt']
            )
        ],
        verbose_name='Attachment File',
    )
    title = models.CharField(max_length=255, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_inventory_attachments',
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at', 'id']
        indexes = [
            models.Index(fields=['inventory_item', '-uploaded_at'], name='invatt_item_date_idx'),
        ]

    @property
    def file_name(self) -> str:
        import os
        return self.title or (os.path.basename(self.file.name) if self.file and self.file.name else '')

    def __str__(self):
        return f"{self.inventory_item.inventory_id}: {self.file_name or 'Attachment'}"


class StockLedger(models.Model):
    """Immutable stock movement ledger linked to every inventory change."""

    class TransactionType(models.TextChoices):
        OPENING = 'OPENING', 'Opening Stock'
        INWARD = 'INWARD', 'Inward Approved'
        ISSUE = 'ISSUE', 'Outgoing Issued'
        ISSUE_CANCEL = 'ISSUE_CANCEL', 'Outgoing Cancelled'
        RETURN = 'RETURN', 'Returned to Inspection'
        INSPECTION_FAULTY = 'INSPECTION_FAULTY', 'Marked Faulty'
        SENT_REPAIR = 'SENT_REPAIR', 'Sent for Repair'
        REPAIR_COMPLETED = 'REPAIR_COMPLETED', 'Repair Completed'
        REPAIR_APPROVED = 'REPAIR_APPROVED', 'Approved for Reuse'
        SCRAP = 'SCRAP', 'Scrapped'
        TRANSFER_DISPATCH = 'TRANSFER_DISPATCH', 'Transfer Dispatched'
        TRANSFER_RECEIVE = 'TRANSFER_RECEIVE', 'Transfer Received'
        TRANSFER_CANCEL = 'TRANSFER_CANCEL', 'Transfer Cancelled / Rejected'
        ADJUSTMENT = 'ADJUSTMENT', 'Manual Adjustment'
        EXCEL_IMPORT = 'EXCEL_IMPORT', 'Excel Import'

    ledger_id = models.CharField(max_length=40, unique=True, db_index=True, blank=True)
    inventory_item = models.ForeignKey(InventoryItem, on_delete=models.PROTECT, related_name='ledger_entries')
    transaction_type = models.CharField(max_length=30, choices=TransactionType.choices, db_index=True)
    reference_id = models.CharField(max_length=50, blank=True, db_index=True)
    quantity_changed = models.IntegerField(default=0)

    available_before = models.PositiveIntegerField(default=0)
    available_after = models.PositiveIntegerField(default=0)
    issued_before = models.PositiveIntegerField(default=0)
    issued_after = models.PositiveIntegerField(default=0)
    returned_before = models.PositiveIntegerField(default=0)
    returned_after = models.PositiveIntegerField(default=0)
    faulty_before = models.PositiveIntegerField(default=0)
    faulty_after = models.PositiveIntegerField(default=0)
    under_repair_before = models.PositiveIntegerField(default=0)
    under_repair_after = models.PositiveIntegerField(default=0)
    in_transit_before = models.PositiveIntegerField(default=0)
    in_transit_after = models.PositiveIntegerField(default=0)
    scrapped_before = models.PositiveIntegerField(default=0)
    scrapped_after = models.PositiveIntegerField(default=0)
    total_before = models.PositiveIntegerField(default=0)
    total_after = models.PositiveIntegerField(default=0)

    division = models.ForeignKey(Division, on_delete=models.PROTECT, related_name='stock_ledgers')
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='stock_ledgers',
    )
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['inventory_item', 'created_at']),
            models.Index(fields=['transaction_type', 'created_at']),
            models.Index(fields=['-created_at', '-id'], name='led_created_id_desc_idx'),
            models.Index(fields=['division', '-created_at'], name='led_div_created_idx'),
        ]

    def save(self, *args, **kwargs):
        if not self.ledger_id:
            self.ledger_id = generate_sequence_code(StockLedger, 'ledger_id', 'LED', width=6)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.ledger_id} | {self.inventory_item.inventory_id} | {self.transaction_type} ({self.quantity_changed})"
