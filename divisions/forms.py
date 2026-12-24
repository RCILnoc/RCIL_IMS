from django import forms
from django.db import IntegrityError, transaction
from django.db.models import Q
from accounts.forms import BootstrapFormMixin
from .models import City, Division


class CityForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = City
        fields = ['name', 'code', 'state', 'remarks', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'e.g. New Delhi'}),
            'code': forms.TextInput(attrs={'placeholder': 'e.g. DEL'}),
            'state': forms.TextInput(attrs={'placeholder': 'e.g. Delhi / NCR'}),
            'remarks': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional operational notes...'}),
        }

    def clean_name(self):
        name = (self.cleaned_data.get('name') or '').strip()
        if City.objects.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(f'City "{name}" already exists.')
        return name


class DivisionForm(BootstrapFormMixin, forms.ModelForm):
    new_city_name = forms.CharField(
        max_length=120,
        required=False,
        label='Or Quick-Create City by Name',
        help_text='Optional fallback if not selecting from the City dropdown or using + New City.',
        widget=forms.TextInput(attrs={'placeholder': 'Enter new city name if needed'}),
    )

    class Meta:
        model = Division
        fields = [
            'division_name',
            'division_code',
            'railway_zone',
            'city',
            'new_city_name',
            'location',
            'in_charge',
            'contact_email',
            'contact_number',
            'remarks',
            'is_active',
        ]
        labels = {
            'division_name': 'Territory Name',
            'division_code': 'Territory Code',
            'railway_zone': 'Section',
            'location': 'Territory Location',
            'in_charge': 'Territory In-Charge',
        }
        widgets = {
            'division_name': forms.TextInput(attrs={'placeholder': 'e.g. Northern Delhi Territory'}),
            'division_code': forms.TextInput(attrs={'placeholder': 'e.g. NR-DEL'}),
            'railway_zone': forms.TextInput(attrs={'placeholder': 'e.g. Northern Section (optional)'}),
            'location': forms.TextInput(attrs={'placeholder': 'Office / DRM building address'}),
            'in_charge': forms.TextInput(attrs={'placeholder': 'Full name & designation'}),
            'contact_email': forms.EmailInput(attrs={'placeholder': 'drm@railways.gov.in'}),
            'contact_number': forms.TextInput(attrs={'placeholder': 'Phone or CUG number'}),
            'remarks': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional remarks...'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        city_qs = City.objects.filter(is_active=True)
        if self.instance and self.instance.pk and self.instance.city_id:
            city_qs = City.objects.filter(Q(is_active=True) | Q(pk=self.instance.city_id))
        self.fields['railway_zone'].required = False
        self.fields['city'].queryset = city_qs.order_by('name')
        self.fields['city'].required = False
        self.fields['city'].empty_label = '-- Select City --'

    def save(self, commit=True):
        instance = super().save(commit=False)
        new_city = (self.cleaned_data.get('new_city_name') or '').strip()
        if new_city:
            with transaction.atomic():
                city_obj = City.objects.filter(name__iexact=new_city).first()
                if city_obj is None:
                    try:
                        city_obj = City.objects.create(name=new_city)
                    except IntegrityError:
                        city_obj = City.objects.get(name__iexact=new_city)
            instance.city = city_obj
        if commit:
            instance.save()
        return instance
