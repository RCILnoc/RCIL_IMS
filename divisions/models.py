from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower


class City(models.Model):
    """Represents a city/hub associated with one or more railway/NOC divisions."""

    name = models.CharField(max_length=120, unique=True, db_index=True, verbose_name='City Name')
    state = models.CharField(max_length=100, blank=True, verbose_name='State / Region')
    code = models.CharField(max_length=20, blank=True, db_index=True, verbose_name='City Code')
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Cities'
        constraints = [
            models.UniqueConstraint(Lower('name'), name='uniq_city_name_ci'),
        ]

    def clean(self):
        if self.name:
            self.name = self.name.strip()
            if City.objects.filter(name__iexact=self.name).exclude(pk=self.pk).exists():
                raise ValidationError({'name': f'City "{self.name}" already exists.'})
        if self.code:
            self.code = self.code.strip().upper()

    def save(self, *args, **kwargs):
        if self.name:
            self.name = self.name.strip()
        if self.code:
            self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code})" if self.code else self.name


class Division(models.Model):
    """Represents a railway/NOC operating division managing stores and network assets."""

    division_name = models.CharField(max_length=150, verbose_name='Territory Name')
    division_code = models.CharField(max_length=30, unique=True, db_index=True, verbose_name='Territory Code')
    railway_zone = models.CharField(max_length=100, blank=True, default='', db_index=True, verbose_name='Section')
    city = models.ForeignKey(
        City,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='divisions',
        verbose_name='City',
    )
    location = models.CharField(max_length=200, verbose_name='Territory Location')
    in_charge = models.CharField(max_length=150, verbose_name='Territory In-Charge')
    contact_email = models.EmailField(blank=True)
    contact_number = models.CharField(max_length=30, blank=True)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['division_name']
        indexes = [
            models.Index(fields=['is_active', 'division_name'], name='div_active_name_idx'),
        ]

    def __str__(self):
        return f"{self.division_name} ({self.division_code})"
