from django import forms
from accounts.forms import BootstrapFormMixin
from .models import RailwayLine, StorageLocation


class RailwayLineForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = RailwayLine
        fields = [
            'division',
            'department',
            'line_name',
            'line_code',
            'station_location',
            'inventory_purpose',
            'remarks',
            'is_active',
        ]
        labels = {
            'division': 'Territory',
            'line_name': 'Railway Line / Section Name',
            'line_code': 'Line / Section Code',
            'station_location': 'Station / Location',
        }
        widgets = {
            'line_name': forms.TextInput(attrs={'placeholder': 'e.g. Lucknow - Moradabad Main Line'}),
            'line_code': forms.TextInput(attrs={'placeholder': 'e.g. LKO-MB-MAIN'}),
            'station_location': forms.TextInput(attrs={'placeholder': 'e.g. Charbagh NOC / Bareilly Junction'}),
            'inventory_purpose': forms.TextInput(attrs={'placeholder': 'e.g. Core MPLS Aggregation & Trackside OFC'}),
            'remarks': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional operational notes or corridor coverage...'}),
        }

    def clean(self):
        cleaned = super().clean()
        division = cleaned.get('division')
        department = cleaned.get('department')
        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen division.')
        return cleaned


class StorageLocationForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = StorageLocation
        fields = [
            'division',
            'department',
            'railway_line',
            'name',
            'code',
            'station_name',
            'rack_bin_info',
            'in_charge',
            'remarks',
            'is_active',
        ]
        labels = {
            'division': 'Territory',
        }
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'e.g. Lucknow Central NOC Store'}),
            'code': forms.TextInput(attrs={'placeholder': 'e.g. LKO-STORE-01'}),
            'station_name': forms.TextInput(attrs={'placeholder': 'e.g. Lucknow Junction'}),
            'rack_bin_info': forms.TextInput(attrs={'placeholder': 'e.g. Rack A1 - Bin 04'}),
            'in_charge': forms.TextInput(attrs={'placeholder': 'Store Keeper / JE Name'}),
            'remarks': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional storage instructions...'}),
        }

    def clean_code(self):
        return (self.cleaned_data.get('code') or '').strip().upper()

    def clean(self):
        cleaned = super().clean()
        division = cleaned.get('division')
        department = cleaned.get('department')
        railway_line = cleaned.get('railway_line')
        code = cleaned.get('code')
        if division and code:
            qs = StorageLocation.objects.filter(division=division, code__iexact=code)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                self.add_error('code', f'Storage code "{code}" already exists in {division.division_code}.')
        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen division.')
        if division and railway_line and railway_line.division_id != division.id:
            self.add_error('railway_line', 'Selected railway line does not belong to the chosen division.')
        return cleaned
