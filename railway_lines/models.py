from django.core.exceptions import ValidationError
from django.db import models
from divisions.models import Division
from departments.models import Department


class RailwayLine(models.Model):
    """Railway line or track section using or returning inventory."""

    line_name = models.CharField(max_length=180, verbose_name='Railway Line / Section Name')
    line_code = models.CharField(max_length=40, unique=True, db_index=True, verbose_name='Line / Section Code')
    division = models.ForeignKey(
        Division,
        on_delete=models.PROTECT,
        related_name='railway_lines',
        verbose_name='Territory',
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='railway_lines',
    )
    station_location = models.CharField(max_length=180, verbose_name='Station / Location')
    inventory_purpose = models.CharField(max_length=255, blank=True)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['division__division_name', 'line_name']
        verbose_name = 'Railway Line / Section'
        verbose_name_plural = 'Railway Lines / Sections'
        indexes = [
            models.Index(fields=['division', 'is_active']),
            models.Index(fields=['line_name']),
        ]

    def clean(self):
        if self.department_id and self.division_id and self.department.division_id != self.division_id:
            raise ValidationError({'department': 'Selected department does not belong to the chosen division.'})

    def __str__(self):
        return f"{self.line_name} ({self.line_code})"


class StorageLocation(models.Model):
    """Warehouse, depot, rack, or store room within a railway division."""

    name = models.CharField(max_length=150, verbose_name='Storage Location Name')
    code = models.CharField(max_length=40)
    division = models.ForeignKey(
        Division,
        on_delete=models.PROTECT,
        related_name='storage_locations',
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='storage_locations',
    )
    railway_line = models.ForeignKey(
        RailwayLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='storage_locations',
    )
    station_name = models.CharField(max_length=150, blank=True)
    rack_bin_info = models.CharField(max_length=150, blank=True, verbose_name='Rack / Bin / Bay')
    in_charge = models.CharField(max_length=150, blank=True)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['division__division_name', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['division', 'code'],
                name='uniq_storage_code_per_division',
            ),
        ]
        indexes = [
            models.Index(fields=['division', 'is_active']),
        ]

    def clean(self):
        if self.department_id and self.division_id and self.department.division_id != self.division_id:
            raise ValidationError({'department': 'Selected department does not belong to the chosen division.'})
        if self.railway_line_id and self.division_id and self.railway_line.division_id != self.division_id:
            raise ValidationError({'railway_line': 'Selected railway line does not belong to the chosen division.'})

    def __str__(self):
        return f"{self.name} ({self.code} - {self.division.division_code})"
