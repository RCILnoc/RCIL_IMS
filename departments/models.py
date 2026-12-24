from django.db import models
from django.db.models import F
from django.db.models.functions import Lower
from divisions.models import Division


class Department(models.Model):
    """Operational railway department configured under a specific division."""

    department_name = models.CharField(max_length=150)
    department_code = models.CharField(max_length=30)
    division = models.ForeignKey(
        Division,
        on_delete=models.PROTECT,
        related_name='departments',
    )
    in_charge = models.CharField(max_length=150, verbose_name='Department In-Charge')
    contact_email = models.EmailField(blank=True)
    contact_number = models.CharField(max_length=30, blank=True)
    contact_details = models.CharField(
        max_length=255,
        blank=True,
        help_text='Office extension, room/depot, or alternate contact info.',
    )
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['division__division_name', 'department_name']
        constraints = [
            models.UniqueConstraint(
                fields=['division', 'department_code'],
                name='uniq_department_code_per_division',
            ),
            models.UniqueConstraint(
                F('division'),
                Lower('department_code'),
                name='uniq_dept_code_ci_per_div',
            ),
        ]
        indexes = [
            models.Index(fields=['division', 'is_active']),
            models.Index(fields=['department_name']),
        ]

    def clean(self):
        if self.department_name:
            self.department_name = self.department_name.strip()
        if self.department_code:
            self.department_code = self.department_code.strip().upper()

    def save(self, *args, **kwargs):
        if self.department_name:
            self.department_name = self.department_name.strip()
        if self.department_code:
            self.department_code = self.department_code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.department_name} - {self.division.division_code}"
