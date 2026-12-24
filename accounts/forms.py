from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    SetPasswordForm,
    UserCreationForm,
    UsernameField,
)
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from .models import CustomUser, SystemSetting


USERNAME_VALIDATOR = UnicodeUsernameValidator(
    message='Enter a valid username with no spaces (letters, digits, and @/./+/-/_ only).'
)


def _admin_password_validators():
    """Return configured password validators without user-attribute similarity for admin provisioning."""
    return [
        validator
        for validator in password_validation.get_default_password_validators()
        if not isinstance(validator, password_validation.UserAttributeSimilarityValidator)
    ]


class BootstrapFormMixin:
    """Applies consistent Bootstrap 5 form-control / form-select styling."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault('class', 'form-check-input')
            elif isinstance(widget, forms.Select):
                widget.attrs.setdefault('class', 'form-select')
            elif isinstance(widget, forms.Textarea):
                widget.attrs.setdefault('class', 'form-control')
                if not widget.attrs.get('rows') or str(widget.attrs.get('rows')) == '10':
                    widget.attrs['rows'] = 3
            else:
                widget.attrs.setdefault('class', 'form-control')

    def full_clean(self):
        super().full_clean()
        for field_name in self.errors:
            if field_name in self.fields:
                widget = self.fields[field_name].widget
                css = widget.attrs.get('class', '')
                if 'is-invalid' not in css.split():
                    widget.attrs['class'] = f'{css} is-invalid'.strip()


def apply_bounded_queryset(field, base_qs, *, is_bound: bool, initial_val=None, limit: int = 250):
    """
    Prevent rendering 100k-1M <option> tags on GET while accepting any valid PK on POST.
    Uses a fast LIMIT (limit+1) probe instead of COUNT(*) on large tables.
    """
    if is_bound:
        field.queryset = base_qs
        return
    pks = list(base_qs.values_list('pk', flat=True)[: limit + 1])
    if len(pks) <= limit:
        field.queryset = base_qs
        return
    kept_pks = pks[:limit]
    if initial_val is not None:
        try:
            init_pk = int(getattr(initial_val, 'pk', initial_val))
            if init_pk not in kept_pks:
                kept_pks.append(init_pk)
        except (TypeError, ValueError):
            pass
    field.queryset = base_qs.filter(pk__in=kept_pks)
    field.widget.attrs['data-ajax-item-select'] = '1'
    existing_help = field.help_text or ''
    hint = f'Showing first {limit} records; use the search box to find any item across the full catalog.'
    field.help_text = f'{existing_help} {hint}'.strip()


class _AdminProvisioningMixin:
    """Shared username/division/password handling for admin-managed user forms."""

    def _configure_username_field(self):
        username_field = self.fields['username']
        other_validators = [
            v for v in username_field.validators if not isinstance(v, UnicodeUsernameValidator)
        ]
        username_field.validators = [USERNAME_VALIDATOR, *other_validators]
        username_field.help_text = 'Required. 150 characters or fewer. Letters, digits, and @/./+/-/_ only (no spaces).'
        username_field.widget.attrs.update({
            'autocomplete': 'off',
            'autocapitalize': 'none',
            'spellcheck': 'false',
            'data-lpignore': 'true',
            'data-1p-ignore': 'true',
            'placeholder': 'e.g. rahul.sharma (no spaces)',
        })
        for attr_name in ('first_name', 'last_name', 'email'):
            if attr_name in self.fields:
                self.fields[attr_name].widget.attrs.update({
                    'autocomplete': 'off',
                    'data-lpignore': 'true',
                    'data-1p-ignore': 'true',
                })

    def _configure_password_fields(self, pwd1_name: str, pwd2_name: str):
        validators = _admin_password_validators()
        self.fields[pwd1_name].help_text = password_validation.password_validators_help_text_html(validators)
        self.fields[pwd1_name].widget.attrs.update({
            'autocomplete': 'new-password',
            'data-lpignore': 'true',
            'data-1p-ignore': 'true',
            'placeholder': 'Minimum 8 characters',
        })
        self.fields[pwd2_name].widget.attrs.update({
            'autocomplete': 'new-password',
            'data-lpignore': 'true',
            'data-1p-ignore': 'true',
            'placeholder': 'Re-enter the same password',
        })

    def _validate_admin_password(self, user, pwd1_name: str):
        password = self.cleaned_data.get(pwd1_name)
        if not password:
            return
        try:
            password_validation.validate_password(
                password,
                user,
                password_validators=_admin_password_validators(),
            )
        except ValidationError as error:
            self.add_error(pwd1_name, error)

    def _validate_division_department(self, cleaned):
        division = cleaned.get('division')
        department = cleaned.get('department')
        if division and department and department.division_id != division.id:
            self.add_error('department', 'Selected department does not belong to the chosen division.')
        return cleaned


class RailwayAuthenticationForm(BootstrapFormMixin, AuthenticationForm):
    username = forms.CharField(
        widget=forms.TextInput(attrs={'autofocus': True, 'placeholder': 'Enter username'})
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={'placeholder': 'Enter password'})
    )

    def clean(self):
        username = (self.cleaned_data.get('username') or '').strip()
        if username:
            matches = list(
                CustomUser.objects.filter(username__iexact=username).values_list('username', flat=True)[:2]
            )
            if len(matches) == 1:
                self.cleaned_data['username'] = matches[0]
        return super().clean()


class AdminUserCreateForm(_AdminProvisioningMixin, BootstrapFormMixin, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = CustomUser
        fields = [
            'username',
            'first_name',
            'last_name',
            'email',
            'role',
            'employee_id',
            'designation',
            'phone_number',
            'division',
            'department',
            'is_active',
        ]
        labels = {
            'division': 'Territory',
        }
        field_classes = {'username': UsernameField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._configure_username_field()
        self._configure_password_fields('password1', 'password2')

    def clean_username(self):
        username = (self.cleaned_data.get('username') or '').strip()
        if username and CustomUser.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError(
                f'Username "{username}" already exists (usernames are case-insensitive).'
            )
        return username

    def clean(self):
        cleaned = super().clean()
        return self._validate_division_department(cleaned)

    def validate_password_for_user(self, user, password_field_name='password2'):
        self._validate_admin_password(user, 'password1')


class AdminUserUpdateForm(_AdminProvisioningMixin, BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = CustomUser
        fields = [
            'username',
            'first_name',
            'last_name',
            'email',
            'role',
            'employee_id',
            'designation',
            'phone_number',
            'division',
            'department',
            'is_active',
        ]
        labels = {
            'division': 'Territory',
        }
        field_classes = {'username': UsernameField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._configure_username_field()

    def clean_username(self):
        username = (self.cleaned_data.get('username') or '').strip()
        if (
            username
            and CustomUser.objects.filter(username__iexact=username)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise forms.ValidationError(
                f'Username "{username}" already exists (usernames are case-insensitive).'
            )
        return username

    def clean(self):
        cleaned = super().clean()
        return self._validate_division_department(cleaned)


class AdminSetPasswordForm(_AdminProvisioningMixin, BootstrapFormMixin, SetPasswordForm):
    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        self._configure_password_fields('new_password1', 'new_password2')

    def validate_password_for_user(self, user, password_field_name='new_password2'):
        self._validate_admin_password(user, 'new_password1')


class UserProfileForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = CustomUser
        fields = ['first_name', 'last_name', 'email', 'phone_number']


class CustomPasswordChangeForm(BootstrapFormMixin, PasswordChangeForm):
    pass


class SystemSettingForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = SystemSetting
        fields = [
            'organization_name',
            'default_railway_zone',
            'enable_percentage_low_stock',
            'low_stock_percentage_threshold',
            'default_minimum_stock_level',
            'items_per_page',
            'enable_overdue_alerts',
            'allow_viewer_shared_reports',
            'support_contact_email',
            'system_notice',
        ]
        widgets = {
            'low_stock_percentage_threshold': forms.NumberInput(attrs={'min': 1, 'max': 99}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['low_stock_percentage_threshold'].required = False

    def clean_low_stock_percentage_threshold(self):
        val = self.cleaned_data.get('low_stock_percentage_threshold')
        if val is None:
            return getattr(self.instance, 'low_stock_percentage_threshold', None) or 50
        return val
