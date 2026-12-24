from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from divisions.models import Division
from departments.models import Department
from railway_lines.models import RailwayLine
from inventory.models import InventoryItem
from inventory.utils import generate_sequence_code


class OutgoingIssue(models.Model):
    """Records inventory issued/handed over to employees, departments, or lines."""

    class Status(models.TextChoices):
        ISSUED = 'ISSUED', 'Issued'
        IN_USE = 'IN_USE', 'In Use'
        PARTIALLY_RETURNED = 'PARTIALLY_RETURNED', 'Partially Returned'
        FULLY_RETURNED = 'FULLY_RETURNED', 'Fully Returned'
        OVERDUE = 'OVERDUE', 'Overdue'
        CANCELLED = 'CANCELLED', 'Cancelled'

    transaction_id = models.CharField(max_length=40, unique=True, db_index=True, blank=True)
    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name='outgoing_issues',
    )
    serial_number = models.CharField(max_length=500, blank=True, db_index=True)
    quantity_issued = models.PositiveIntegerField()
    quantity_returned = models.PositiveIntegerField(default=0)

    # Recipient details
    recipient_name = models.CharField(max_length=150, db_index=True, verbose_name='Recipient Full Name')
    employee_id = models.CharField(max_length=60, db_index=True, verbose_name='Employee ID')
    email = models.EmailField(blank=True, db_index=True, verbose_name='Email Address')
    mobile_number = models.CharField(max_length=30, blank=True)
    designation = models.CharField(max_length=120, blank=True)

    # Assignment details
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name='outgoing_issues')
    division = models.ForeignKey(Division, on_delete=models.PROTECT, related_name='outgoing_issues')
    railway_line = models.ForeignKey(
        RailwayLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='outgoing_issues',
    )
    station_location = models.CharField(max_length=180, blank=True, verbose_name='Station / Location')

    issue_date = models.DateField(default=timezone.localdate, db_index=True)
    expected_return_date = models.DateField(null=True, blank=True, db_index=True)
    actual_return_date = models.DateField(null=True, blank=True)

    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='issued_transactions',
    )
    purpose_of_issue = models.CharField(max_length=255)
    delivery_challan_document = models.FileField(
        upload_to='outgoing_challans/',
        null=True,
        blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg'])],
        verbose_name='Delivery Challan Document',
    )
    handover_remarks = models.TextField(blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.ISSUED, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-issue_date', '-id']
        indexes = [
            models.Index(fields=['division', 'status']),
            models.Index(fields=['employee_id', 'recipient_name']),
            models.Index(fields=['expected_return_date', 'status']),
            models.Index(fields=['-issue_date', '-id'], name='out_date_id_desc_idx'),
            models.Index(fields=['inventory_item', 'status'], name='out_item_status_idx'),
            models.Index(fields=['railway_line', 'issue_date'], name='out_line_date_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(quantity_issued__gt=0), name='chk_out_qty_pos'),
            models.CheckConstraint(
                condition=Q(quantity_returned__lte=F('quantity_issued')),
                name='chk_out_ret_lte_issued',
            ),
        ]

    def clean(self):
        if self.quantity_issued is not None and self.quantity_issued <= 0:
            raise ValidationError({'quantity_issued': 'Quantity issued must be greater than zero.'})
        if (
            self.quantity_issued is not None
            and self.quantity_returned is not None
            and self.quantity_returned > self.quantity_issued
        ):
            raise ValidationError({'quantity_returned': 'Returned quantity cannot exceed issued quantity.'})
        if self.department_id and self.division_id and self.department.division_id != self.division_id:
            raise ValidationError({'department': 'Selected department does not belong to the chosen division.'})
        if self.railway_line_id and self.division_id and self.railway_line.division_id != self.division_id:
            raise ValidationError({'railway_line': 'Selected railway line does not belong to the chosen division.'})
        if self.inventory_item_id and self.division_id and self.inventory_item.division_id != self.division_id:
            raise ValidationError({'division': 'Issue division must match the inventory item division.'})

    @property
    def remaining_quantity(self) -> int:
        return max(0, self.quantity_issued - self.quantity_returned)

    @property
    def is_overdue(self) -> bool:
        if not self.expected_return_date:
            return False
        if self.status in (self.Status.FULLY_RETURNED, self.Status.CANCELLED):
            return False
        if self.remaining_quantity <= 0:
            return False
        return self.expected_return_date < timezone.localdate()

    @property
    def effective_status(self) -> str:
        if self.is_overdue:
            return self.Status.OVERDUE
        return self.status

    @property
    def effective_status_label(self) -> str:
        if self.is_overdue:
            return 'Overdue'
        return self.get_status_display()

    def save(self, *args, **kwargs):
        if not self.transaction_id:
            self.transaction_id = generate_sequence_code(OutgoingIssue, 'transaction_id', 'OUT', width=5)
        if not self.serial_number and self.inventory_item_id and self.inventory_item.serial_number:
            self.serial_number = self.inventory_item.serial_number
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.transaction_id} - {self.inventory_item.item_name} -> {self.recipient_name}"
