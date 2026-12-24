from django.conf import settings
from django.db import models
from inventory.utils import generate_sequence_code


class ExcelImportLog(models.Model):
    """Tracks Excel file import previews, auto-created masters, and created/updated/skipped/failed counts."""

    class ImportType(models.TextChoices):
        INVENTORY_MASTER = 'INVENTORY_MASTER', 'Inventory Master'
        OUTGOING = 'OUTGOING', 'Outgoing Inventory'
        INWARD = 'INWARD', 'Inward Inventory'
        RETURNS = 'RETURNS', 'Returned / Faulty Inventory'

    class DuplicateMode(models.TextChoices):
        SKIP = 'SKIP', 'Skip Duplicate Records'
        UPDATE = 'UPDATE', 'Update Existing Records'
        FAIL = 'FAIL', 'Reject Duplicates as Errors'

    class Status(models.TextChoices):
        PREVIEW = 'PREVIEW', 'Previewed (Pending Confirmation)'
        COMPLETED = 'COMPLETED', 'Imported Successfully'
        PARTIAL = 'PARTIAL', 'Partially Imported (Valid Rows Only)'
        CANCELLED = 'CANCELLED', 'Cancelled'
        FAILED = 'FAILED', 'Failed Validation'

    batch_id = models.CharField(max_length=40, unique=True, db_index=True, blank=True)
    import_type = models.CharField(max_length=30, choices=ImportType.choices, db_index=True)
    file_name = models.CharField(max_length=255)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='excel_import_logs',
    )
    auto_create_missing = models.BooleanField(default=True)
    duplicate_mode = models.CharField(
        max_length=15,
        choices=DuplicateMode.choices,
        default=DuplicateMode.SKIP,
    )
    total_rows = models.PositiveIntegerField(default=0)
    created_rows = models.PositiveIntegerField(default=0)
    updated_rows = models.PositiveIntegerField(default=0)
    skipped_rows = models.PositiveIntegerField(default=0)
    failed_rows = models.PositiveIntegerField(default=0)
    imported_rows = models.PositiveIntegerField(default=0)
    rejected_rows = models.PositiveIntegerField(default=0)
    auto_created_summary = models.JSONField(default=dict, blank=True)
    error_summary = models.TextField(blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.PREVIEW, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def save(self, *args, **kwargs):
        if not self.batch_id:
            self.batch_id = generate_sequence_code(ExcelImportLog, 'batch_id', 'IMP', width=5)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.batch_id} ({self.get_import_type_display()}) - {self.status}"
