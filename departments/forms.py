from django import forms
from accounts.forms import BootstrapFormMixin
from .models import Department


class DepartmentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Department
        fields = [
            'division',
            'department_name',
            'department_code',
            'in_charge',
            'contact_email',
            'contact_number',
            'contact_details',
            'remarks',
            'is_active',
        ]
        labels = {
            'division': 'Territory',
        }
        widgets = {
            'department_name': forms.TextInput(attrs={'placeholder': 'e.g. Signal & Telecom (S&T)'}),
            'department_code': forms.TextInput(attrs={'placeholder': 'e.g. ST'}),
            'in_charge': forms.TextInput(attrs={'placeholder': 'e.g. Sr. DSTE / Dy. CEE'}),
            'contact_email': forms.EmailInput(attrs={'placeholder': 'e.g. dept@railnet.gov.in'}),
            'contact_number': forms.TextInput(attrs={'placeholder': 'e.g. +91-98100-00000'}),
            'contact_details': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Office address or extension details...'}),
            'remarks': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional notes...'}),
        }

    def clean_department_code(self):
        return (self.cleaned_data.get('department_code') or '').strip().upper()

    def clean(self):
        cleaned = super().clean()
        division = cleaned.get('division')
        code = cleaned.get('department_code')
        if division and code:
            qs = self._meta.model.objects.filter(division=division, department_code__iexact=code)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                self.add_error('department_code', f'Department code "{code}" already exists in {division.division_code}.')
        if self.instance and self.instance.pk and division and division.id != self.instance.division_id:
            if (
                self.instance.inventory_items.exists()
                or self.instance.outgoing_issues.exists()
                or self.instance.inward_receipts.exists()
            ):
                self.add_error('division', 'Cannot move department to another division while inventory or transactions exist.')
        return cleaned
