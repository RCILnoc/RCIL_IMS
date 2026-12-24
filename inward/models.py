from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from divisions.models import Division
from departments.models import Department
from railway_lines.models import RailwayLine
from inventory.models import InventoryItem, ItemCategory
from inventory.utils import generate_sequence_code


class InwardReceipt(models.Model):
    """Records inventory received into railway stores with source, reason, and inspection gating."""

    class InwardType(models.TextChoices):
        NEW_PURCHASE = 'NEW_PURCHASE', 'New Purchase'
        TRANSFER_DIVISION = 'TRANSFER_DIVISION', 'Transfer from Another Division'
        TRANSFER_DEPARTMENT = 'TRANSFER_DEPARTMENT', 'Transfer from Another Department'
        RETURNED_EMPLOYEE = 'RETURNED_EMPLOYEE', 'Returned by Employee'
        RETURNED_LINE = 'RETURNED_LINE', 'Returned from Railway Line/Section'
        AFTER_REPAIR = 'AFTER_REPAIR', 'Received After Repair'
        REPLACEMENT = 'REPLACEMENT', 'Replacement Inventory'
        OTHER = 'OTHER', 'Other'

    class InspectionStatus(models.TextChoices):
        PENDING_INSPECTION = 'PENDING_INSPECTION', 'Pending Inspection'
        RECEIVED = 'RECEIVED', 'Received'
        APPROVED = 'APPROVED', 'Approved'
        PARTIALLY_ACCEPTED = 'PARTIALLY_ACCEPTED', 'Partially Accepted'
        REJECTED = 'REJECTED', 'Rejected'

    transaction_id = models.CharField(max_length=40, unique=True, db_index=True, blank=True)
    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name='inward_receipts',
    )
    item_category = models.ForeignKey(
        ItemCategory,
        on_delete=models.PROTECT,
        related_name='inward_receipts',
    )
    inward_type = models.CharField(max_length=30, choices=InwardType.choices, db_index=True)

    quantity_received = models.PositiveIntegerField()
    accepted_quantity = models.PositiveIntegerField(default=0)
    rejected_quantity = models.PositiveIntegerField(default=0)

    # Source metadata
    received_from = models.CharField(max_length=180, verbose_name='Received From')
    source_division = models.ForeignKey(
        Division,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sourced_inward_receipts',
    )
    source_department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sourced_inward_receipts',
    )
    source_location = models.CharField(max_length=180, blank=True)
    supplier_vendor = models.CharField(max_length=180, blank=True, verbose_name='Supplier / Vendor Name')
    purchase_order_number = models.CharField(max_length=80, blank=True, db_index=True)
    invoice_number = models.CharField(max_length=80, blank=True, db_index=True)

    # Receiving division/store metadata
    receiving_division = models.ForeignKey(
        Division,
        on_delete=models.PROTECT,
        related_name='inward_receipts',
        verbose_name='Railway Division Receiving Inventory',
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name='inward_receipts',
    )
    railway_line = models.ForeignKey(
        RailwayLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inward_receipts',
    )
    receiving_location = models.CharField(max_length=180, verbose_name='Receiving Location')

    received_date = models.DateField(default=timezone.localdate, db_index=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_inward_transactions',
    )
    reason_for_receiving = models.CharField(max_length=255)
    item_condition = models.CharField(
        max_length=20,
        choices=InventoryItem.Condition.choices,
        default=InventoryItem.Condition.NEW,
    )
    inspection_status = models.CharField(
        max_length=25,
        choices=InspectionStatus.choices,
        default=InspectionStatus.PENDING_INSPECTION,
        db_index=True,
    )
    supporting_document = models.FileField(
        upload_to='inward_docs/',
        null=True,
        blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg'])],
        verbose_name='Purchase Order (PO) Document',
    )
    remarks = models.TextField(blank=True)

    stock_posted = models.BooleanField(default=False, db_index=True)
    inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inspected_inward_transactions',
    )
    inspected_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-received_date', '-id']
        indexes = [
            models.Index(fields=['receiving_division', 'inspection_status']),
            models.Index(fields=['inward_type', 'received_date']),
            models.Index(fields=['-received_date', '-id'], name='inw_date_id_desc_idx'),
            models.Index(fields=['inventory_item', 'received_date'], name='inw_item_date_idx'),
            models.Index(fields=['railway_line', 'received_date'], name='inw_line_date_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(quantity_received__gt=0), name='chk_inw_qty_pos'),
            models.CheckConstraint(
                condition=Q(accepted_quantity__lte=F('quantity_received'))
                & Q(rejected_quantity__lte=F('quantity_received')),
                name='chk_inw_acc_rej_lte_rec',
            ),
        ]

    def clean(self):
        if self.quantity_received is not None and self.quantity_received <= 0:
            raise ValidationError({'quantity_received': 'Quantity received must be greater than zero.'})
        if self.quantity_received is not None and (self.accepted_quantity + self.rejected_quantity) > self.quantity_received:
            raise ValidationError('Accepted + rejected quantity cannot exceed received quantity.')
        if self.department_id and self.receiving_division_id and self.department.division_id != self.receiving_division_id:
            raise ValidationError({'department': 'Selected department does not belong to the receiving division.'})
        if self.railway_line_id and self.receiving_division_id and self.railway_line.division_id != self.receiving_division_id:
            raise ValidationError({'railway_line': 'Selected railway line does not belong to the receiving division.'})
        if self.source_department_id and self.source_division_id and self.source_department.division_id != self.source_division_id:
            raise ValidationError({'source_department': 'Source department does not belong to the source division.'})
        if self.inventory_item_id and self.receiving_division_id and self.inventory_item.division_id != self.receiving_division_id:
            raise ValidationError({'receiving_division': 'Receiving division must match the inventory item division.'})

    def save(self, *args, **kwargs):
        if not self.transaction_id:
            self.transaction_id = generate_sequence_code(InwardReceipt, 'transaction_id', 'INW', width=5)
        if not self.item_category_id and self.inventory_item_id:
            self.item_category = self.inventory_item.category
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.transaction_id} - {self.inventory_item.item_name} ({self.quantity_received})"
