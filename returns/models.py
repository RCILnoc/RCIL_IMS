from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone
from divisions.models import Division
from departments.models import Department
from railway_lines.models import RailwayLine
from inventory.models import InventoryItem
from inventory.utils import generate_sequence_code
from outgoing.models import OutgoingIssue


class ReturnedFaultyItem(models.Model):
    """Records inventory returned from employees/lines and tracks inspection, repair, or scrap."""

    class ReturnReason(models.TextChoices):
        FAULTY_EQUIPMENT = 'FAULTY_EQUIPMENT', 'Faulty Equipment'
        PHYSICALLY_DAMAGED = 'PHYSICALLY_DAMAGED', 'Physically Damaged'
        NOT_WORKING = 'NOT_WORKING', 'Not Working'
        EXPIRED = 'EXPIRED', 'Expired'
        END_OF_SERVICE_LIFE = 'END_OF_SERVICE_LIFE', 'End of Service Life'
        REPLACEMENT_REQUIRED = 'REPLACEMENT_REQUIRED', 'Replacement Required'
        EXCESS_INVENTORY = 'EXCESS_INVENTORY', 'Excess Inventory'
        NO_LONGER_REQUIRED = 'NO_LONGER_REQUIRED', 'No Longer Required'
        OTHER = 'OTHER', 'Other'

    class RepairStatus(models.TextChoices):
        PENDING_INSPECTION = 'PENDING_INSPECTION', 'Pending Inspection'
        CONFIRMED_FAULTY = 'CONFIRMED_FAULTY', 'Faulty (Confirmed)'
        UNDER_REPAIR = 'UNDER_REPAIR', 'Under Repair'
        REPAIR_COMPLETED = 'REPAIR_COMPLETED', 'Repair Completed'
        SENT_TO_VENDOR = 'SENT_TO_VENDOR', 'Sent to Vendor'
        BEYOND_REPAIR = 'BEYOND_REPAIR', 'Beyond Repair'
        READY_FOR_REUSE = 'READY_FOR_REUSE', 'Ready for Reuse'
        SCRAPPED = 'SCRAPPED', 'Scrapped'

    class ReturnSource(models.TextChoices):
        FROM_ISSUED = 'FROM_ISSUED', 'Returned from Issued Stock'
        FROM_STORE = 'FROM_STORE', 'Faulty / Expired from Store Stock'

    transaction_id = models.CharField(max_length=40, unique=True, db_index=True, blank=True)
    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name='return_records',
    )
    outgoing_issue = models.ForeignKey(
        OutgoingIssue,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='return_records',
    )
    serial_number = models.CharField(max_length=500, blank=True, db_index=True)
    returned_quantity = models.PositiveIntegerField()
    return_source = models.CharField(
        max_length=20,
        choices=ReturnSource.choices,
        default=ReturnSource.FROM_ISSUED,
    )

    returned_by_name = models.CharField(max_length=150, verbose_name='Returned By')
    employee_id = models.CharField(max_length=60, blank=True, db_index=True)
    email = models.EmailField(blank=True)

    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name='return_records')
    division = models.ForeignKey(Division, on_delete=models.PROTECT, related_name='return_records')
    railway_line = models.ForeignKey(
        RailwayLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='return_records',
    )
    station_location = models.CharField(max_length=180, blank=True, verbose_name='Station / Location')

    original_issue_date = models.DateField(null=True, blank=True)
    return_date = models.DateField(default=timezone.localdate, db_index=True)

    reason_for_return = models.CharField(max_length=30, choices=ReturnReason.choices, db_index=True)
    fault_description = models.TextField(blank=True)
    physical_condition = models.CharField(
        max_length=20,
        choices=InventoryItem.Condition.choices,
        default=InventoryItem.Condition.FAULTY,
    )
    inspection_remarks = models.TextField(blank=True)

    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_returns',
    )
    inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inspected_returns',
    )
    supporting_document = models.FileField(
        upload_to='return_docs/',
        null=True,
        blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg'])],
        verbose_name='Material Return Note (MRN) Document',
    )
    final_remarks = models.TextField(blank=True)
    repair_status = models.CharField(
        max_length=25,
        choices=RepairStatus.choices,
        default=RepairStatus.PENDING_INSPECTION,
        db_index=True,
    )

    inspected_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-return_date', '-id']
        indexes = [
            models.Index(fields=['division', 'repair_status']),
            models.Index(fields=['reason_for_return', 'return_date']),
            models.Index(fields=['-return_date', '-id'], name='ret_date_id_desc_idx'),
            models.Index(fields=['inventory_item', 'return_date'], name='ret_item_date_idx'),
            models.Index(fields=['repair_status', 'return_date'], name='ret_status_date_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(returned_quantity__gt=0), name='chk_ret_qty_pos'),
        ]

    def clean(self):
        if self.returned_quantity is not None and self.returned_quantity <= 0:
            raise ValidationError({'returned_quantity': 'Returned quantity must be greater than zero.'})
        if self.department_id and self.division_id and self.department.division_id != self.division_id:
            raise ValidationError({'department': 'Selected department does not belong to the chosen division.'})
        if self.railway_line_id and self.division_id and self.railway_line.division_id != self.division_id:
            raise ValidationError({'railway_line': 'Selected railway line does not belong to the chosen division.'})
        if self.inventory_item_id and self.division_id and self.inventory_item.division_id != self.division_id:
            raise ValidationError({'division': 'Return division must match the inventory item division.'})

    @property
    def is_faulty_reason(self) -> bool:
        return self.reason_for_return in (
            self.ReturnReason.FAULTY_EQUIPMENT,
            self.ReturnReason.PHYSICALLY_DAMAGED,
            self.ReturnReason.NOT_WORKING,
            self.ReturnReason.EXPIRED,
            self.ReturnReason.END_OF_SERVICE_LIFE,
            self.ReturnReason.REPLACEMENT_REQUIRED,
        )

    def save(self, *args, **kwargs):
        if not self.transaction_id:
            self.transaction_id = generate_sequence_code(ReturnedFaultyItem, 'transaction_id', 'RET', width=5)
        if not self.serial_number and self.inventory_item_id and self.inventory_item.serial_number:
            self.serial_number = self.inventory_item.serial_number
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.transaction_id} - {self.inventory_item.item_name} ({self.get_repair_status_display()})"
