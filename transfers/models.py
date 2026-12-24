from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from divisions.models import Division
from departments.models import Department
from railway_lines.models import StorageLocation
from inventory.models import InventoryItem
from inventory.utils import generate_sequence_code


class InterDivisionTransfer(models.Model):
    """Tracks stock transfers across railway divisions with strict in-transit accounting."""

    class Status(models.TextChoices):
        PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending Approval'
        APPROVED = 'APPROVED', 'Approved'
        DISPATCHED = 'DISPATCHED', 'Dispatched'
        IN_TRANSIT = 'IN_TRANSIT', 'In Transit'
        RECEIVED = 'RECEIVED', 'Received'
        REJECTED = 'REJECTED', 'Rejected'
        CANCELLED = 'CANCELLED', 'Cancelled'

    transfer_id = models.CharField(max_length=40, unique=True, db_index=True, blank=True)
    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name='outgoing_transfers',
    )
    destination_inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incoming_transfers',
    )
    quantity_transferred = models.PositiveIntegerField()
    serial_number = models.CharField(
        max_length=500,
        blank=True,
        verbose_name='Transferred Serial Number(s)',
    )

    sending_division = models.ForeignKey(
        Division,
        on_delete=models.PROTECT,
        related_name='sent_transfers',
    )
    receiving_division = models.ForeignKey(
        Division,
        on_delete=models.PROTECT,
        related_name='received_transfers',
    )
    sending_department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name='sent_transfers',
    )
    receiving_department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name='received_transfers',
    )
    sending_location = models.CharField(max_length=180)
    receiving_location = models.CharField(max_length=180)
    receiving_storage_location = models.ForeignKey(
        StorageLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transfer_destinations',
    )

    transfer_date = models.DateField(default=timezone.localdate, db_index=True)
    transfer_reason = models.CharField(max_length=255)
    str_document = models.FileField(
        upload_to='transfer_str_docs/',
        null=True,
        blank=True,
        validators=[FileExtensionValidator(['pdf', 'jpg', 'jpeg'])],
        verbose_name='STR Document',
    )

    authorized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='authorized_transfers',
    )
    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dispatched_transfers',
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_transfers',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_transfers',
    )

    dispatch_remarks = models.TextField(blank=True)
    receiving_remarks = models.TextField(blank=True)
    status = models.CharField(
        max_length=25,
        choices=Status.choices,
        default=Status.PENDING_APPROVAL,
        db_index=True,
    )

    dispatched_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-transfer_date', '-id']
        indexes = [
            models.Index(fields=['sending_division', 'status']),
            models.Index(fields=['receiving_division', 'status']),
            models.Index(fields=['-transfer_date', '-id'], name='trf_date_id_desc_idx'),
            models.Index(fields=['inventory_item', 'created_at'], name='trf_item_created_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(quantity_transferred__gt=0), name='chk_trf_qty_pos'),
            models.CheckConstraint(
                condition=~Q(sending_division=F('receiving_division')),
                name='chk_trf_diff_divisions',
            ),
        ]

    def clean(self):
        if self.quantity_transferred is not None and self.quantity_transferred <= 0:
            raise ValidationError({'quantity_transferred': 'Quantity transferred must be greater than zero.'})
        if self.sending_division_id and self.receiving_division_id and self.sending_division_id == self.receiving_division_id:
            raise ValidationError({'receiving_division': 'Receiving division must differ from sending division.'})
        if self.sending_department_id and self.sending_division_id and self.sending_department.division_id != self.sending_division_id:
            raise ValidationError({'sending_department': 'Sending department does not belong to the sending division.'})
        if self.receiving_department_id and self.receiving_division_id and self.receiving_department.division_id != self.receiving_division_id:
            raise ValidationError({'receiving_department': 'Receiving department does not belong to the receiving division.'})
        if self.receiving_storage_location_id and self.receiving_division_id and self.receiving_storage_location.division_id != self.receiving_division_id:
            raise ValidationError({'receiving_storage_location': 'Storage location does not belong to the receiving division.'})

    @property
    def is_in_transit_bucket(self) -> bool:
        return self.status in (self.Status.DISPATCHED, self.Status.IN_TRANSIT)

    def save(self, *args, **kwargs):
        if not self.transfer_id:
            self.transfer_id = generate_sequence_code(InterDivisionTransfer, 'transfer_id', 'TRF', width=5)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.transfer_id}: {self.sending_division.division_code} -> {self.receiving_division.division_code}"
