from django.contrib.auth.models import AbstractUser
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower
from divisions.models import Division
from departments.models import Department


class CustomUser(AbstractUser):
    """Railway Inventory user with strict backend-enforced role access."""

    class Role(models.TextChoices):
        ADMIN = 'ADMIN', 'Admin'
        VIEWER = 'VIEWER', 'Viewer'

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.VIEWER,
        db_index=True,
    )
    employee_id = models.CharField(max_length=50, blank=True, db_index=True)
    designation = models.CharField(max_length=120, blank=True)
    phone_number = models.CharField(max_length=30, blank=True)
    division = models.ForeignKey(
        Division,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='users',
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='users',
    )

    class Meta:
        ordering = ['username']
        constraints = [
            models.UniqueConstraint(Lower('username'), name='uniq_customuser_username_ci'),
        ]

    def clean(self):
        super().clean()
        if self.department_id and self.division_id and self.department.division_id != self.division_id:
            raise ValidationError({'department': 'Selected department does not belong to the chosen division.'})

    def save(self, *args, **kwargs):
        if self.is_superuser:
            self.role = self.Role.ADMIN
        super().save(*args, **kwargs)

    @property
    def is_admin_role(self) -> bool:
        return bool(self.is_authenticated and (self.is_superuser or self.role == self.Role.ADMIN))

    @property
    def is_viewer_role(self) -> bool:
        return bool(self.is_authenticated and not self.is_admin_role and self.role == self.Role.VIEWER)

    @property
    def role_display(self) -> str:
        return 'Admin' if self.is_admin_role else 'Viewer'

    @property
    def full_display_name(self) -> str:
        full = self.get_full_name().strip()
        return full if full else self.username


class SystemSetting(models.Model):
    """Singleton system configuration managed exclusively by Admins."""

    organization_name = models.CharField(
        max_length=200,
        default='MPLS NOC IMS',
    )
    default_railway_zone = models.CharField(max_length=100, default='Northern Railway')
    default_minimum_stock_level = models.PositiveIntegerField(default=5)
    enable_percentage_low_stock = models.BooleanField(
        default=True,
        verbose_name='Enable Default Percentage Low-Stock Alert',
        help_text='Automatically flag items as Low Stock when available stock drops to or below the default percentage below.',
    )
    low_stock_percentage_threshold = models.PositiveSmallIntegerField(
        default=50,
        validators=[MinValueValidator(1), MaxValueValidator(99)],
        verbose_name='Default Low-Stock Trigger (%)',
        help_text='Default percentage threshold (1–99%, default 50%) for items using Auto % low-stock alerts.',
    )
    enable_overdue_alerts = models.BooleanField(default=True)
    allow_viewer_shared_reports = models.BooleanField(default=True)
    items_per_page = models.PositiveIntegerField(default=25, validators=[MinValueValidator(1)])
    support_contact_email = models.EmailField(blank=True, default='inventory-control@railways.gov.in')
    system_notice = models.CharField(
        max_length=255,
        blank=True,
        default='Ensure all inward receipts and faulty returns undergo mandatory store inspection before stock posting.',
    )
    updated_by = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_settings',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'System Setting'
        verbose_name_plural = 'System Settings'

    def __str__(self):
        return self.organization_name

    def save(self, *args, **kwargs):
        prev_low_cfg = None
        if self.pk and not self._state.adding:
            prev_low_cfg = (
                SystemSetting.objects.filter(pk=self.pk)
                .values_list('enable_percentage_low_stock', 'low_stock_percentage_threshold')
                .first()
            )
        super().save(*args, **kwargs)
        cache.delete('system_setting_solo_v1')
        cache.delete('system_items_per_page_v1')
        if prev_low_cfg != (
            self.enable_percentage_low_stock,
            self.low_stock_percentage_threshold,
        ):
            from inventory.models import InventoryItem

            InventoryItem.sync_all_low_stock_statuses()
        cache.delete('dashboard_kpis_payload_v1')

    @classmethod
    def get_solo(cls):
        cached = cache.get('system_setting_solo_v1')
        if cached is not None:
            return cached
        obj, _ = cls.objects.get_or_create(pk=1)
        cache.set('system_setting_solo_v1', obj, 60)
        return obj
