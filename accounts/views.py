import hashlib
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.views import LoginView, LogoutView
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit.models import ActivityLog
from audit.services import log_activity
from inventory.utils import get_page_size, get_safe_next_url
from .forms import (
    AdminSetPasswordForm,
    AdminUserCreateForm,
    AdminUserUpdateForm,
    CustomPasswordChangeForm,
    RailwayAuthenticationForm,
    SystemSettingForm,
    UserProfileForm,
)
from .models import CustomUser, SystemSetting
from .permissions import admin_required, viewer_or_admin_required

logger = logging.getLogger('railway_inventory')


def _login_client_ip(request) -> str:
    """Resolve client IP, trusting X-Forwarded-For only when BEHIND_REVERSE_PROXY is enabled."""
    if getattr(settings, 'USE_X_FORWARDED_HOST', False):
        xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if xff:
            return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', 'unknown') or 'unknown'


def _login_throttle_keys(request, username: str) -> tuple[str, str]:
    ip = _login_client_ip(request)
    ip_digest = hashlib.sha256(ip.encode('utf-8')).hexdigest()[:24]
    ip_key = f'login_fail_ip_{ip_digest}'
    user_key = ''
    if username:
        user_digest = hashlib.sha256(f'{ip}:{username.lower()}'.encode('utf-8')).hexdigest()[:24]
        user_key = f'login_fail_u_{user_digest}'
    return ip_key, user_key


def _increment_throttle_counter(key: str, timeout: int) -> None:
    if not key:
        return
    cache.add(key, 0, timeout)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout)


class RailwayLoginView(LoginView):
    template_name = 'accounts/login.html'
    authentication_form = RailwayAuthenticationForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        username = (request.POST.get('username') or '').strip()
        ip_key, user_key = _login_throttle_keys(request, username)
        max_attempts = getattr(settings, 'LOGIN_RATE_LIMIT_MAX_ATTEMPTS', 8)

        if (user_key and cache.get(user_key, 0) >= max_attempts) or cache.get(ip_key, 0) >= max_attempts * 3:
            logger.warning(
                'Login rate limit triggered for ip=%s username=%s',
                _login_client_ip(request),
                username or '<blank>',
            )
            form = self.get_form()
            context = self.get_context_data(
                form=form,
                rate_limit_error='Too many failed sign-in attempts. Please wait a few minutes and try again.',
            )
            return self.render_to_response(context, status=429)

        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        username = (self.request.POST.get('username') or '').strip()
        ip_key, user_key = _login_throttle_keys(self.request, username)
        window = getattr(settings, 'LOGIN_RATE_LIMIT_WINDOW_SECONDS', 300)
        _increment_throttle_counter(ip_key, window)
        _increment_throttle_counter(user_key, window)
        return super().form_invalid(form)

    def form_valid(self, form):
        username = form.get_user().username
        _, user_key = _login_throttle_keys(self.request, username)
        if user_key:
            cache.delete(user_key)
        response = super().form_valid(form)
        log_activity(
            user=self.request.user,
            action=ActivityLog.Action.LOGIN,
            module='Authentication',
            remarks=f'User {self.request.user.username} logged in as {self.request.user.role_display}',
            request=self.request,
        )
        return response


class RailwayLogoutView(LogoutView):
    def dispatch(self, request, *args, **kwargs):
        if request.method == 'POST' and request.user.is_authenticated:
            log_activity(
                user=request.user,
                action=ActivityLog.Action.LOGOUT,
                module='Authentication',
                remarks=f'User {request.user.username} logged out',
                request=request,
            )
        return super().dispatch(request, *args, **kwargs)


@admin_required
def user_list(request):
    q = request.GET.get('q', '').strip()
    role = request.GET.get('role', '').strip()
    qs = CustomUser.objects.select_related('division', 'department').all()

    if q:
        qs = qs.filter(
            Q(username__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(email__icontains=q)
            | Q(employee_id__icontains=q)
            | Q(designation__icontains=q)
        )
    if role:
        qs = qs.filter(role=role)

    paginator = Paginator(qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'accounts/user_list.html', {
        'page_obj': page_obj,
        'q': q,
        'role': role,
        'role_choices': CustomUser.Role.choices,
    })


@admin_required
def user_detail(request, pk):
    target_user = get_object_or_404(CustomUser.objects.select_related('division', 'department'), pk=pk)
    recent_logs = ActivityLog.objects.filter(user=target_user).order_by('-created_at')[:20]
    return render(request, 'accounts/user_detail.html', {
        'target_user': target_user,
        'recent_logs': recent_logs,
    })


@admin_required
def user_create(request):
    if request.method == 'POST':
        form = AdminUserCreateForm(request.POST)
        if form.is_valid():
            new_user = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.USER_MANAGE,
                module='User Management',
                transaction_id=new_user.username,
                updated_value={'username': new_user.username, 'role': new_user.role, 'is_active': new_user.is_active},
                remarks=f'Created user account {new_user.username} ({new_user.role_display})',
                request=request,
            )
            messages.success(request, f'User account "{new_user.username}" created with {new_user.role_display} role.')
            return redirect('accounts:user_list')
    else:
        form = AdminUserCreateForm()
    return render(request, 'accounts/user_form.html', {'form': form, 'mode': 'Create'})


@admin_required
def user_edit(request, pk):
    target_user = get_object_or_404(CustomUser, pk=pk)
    if request.method == 'POST':
        old_data = {'role': target_user.role, 'is_active': target_user.is_active, 'email': target_user.email}
        form = AdminUserUpdateForm(request.POST, instance=target_user)
        if form.is_valid():
            with transaction.atomic():
                locked_user = CustomUser.objects.select_for_update().get(pk=target_user.pk)
                new_role = form.cleaned_data.get('role')
                new_active = form.cleaned_data.get('is_active')
                will_be_admin = locked_user.is_superuser or new_role == CustomUser.Role.ADMIN
                if locked_user.is_admin_role and (not new_active or not will_be_admin):
                    other_active_admins = (
                        CustomUser.objects.select_for_update()
                        .filter(is_active=True)
                        .filter(Q(is_superuser=True) | Q(role=CustomUser.Role.ADMIN))
                        .exclude(pk=locked_user.pk)
                        .exists()
                    )
                    if not other_active_admins:
                        form.add_error(None, 'Cannot deactivate or demote the last active Admin account.')
                        return render(request, 'accounts/user_form.html', {
                            'form': form,
                            'mode': 'Edit',
                            'target_user': target_user,
                        })
                updated_user = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.USER_MANAGE,
                module='User Management',
                transaction_id=updated_user.username,
                previous_value=old_data,
                updated_value={'role': updated_user.role, 'is_active': updated_user.is_active, 'email': updated_user.email},
                remarks=f'Updated user account {updated_user.username}',
                request=request,
            )
            messages.success(request, f'User "{updated_user.username}" updated successfully.')
            return redirect('accounts:user_list')
    else:
        form = AdminUserUpdateForm(instance=target_user)
    return render(request, 'accounts/user_form.html', {
        'form': form,
        'mode': 'Edit',
        'target_user': target_user,
    })


@admin_required
def user_reset_password(request, pk):
    target_user = get_object_or_404(CustomUser, pk=pk)
    if request.method == 'POST':
        form = AdminSetPasswordForm(target_user, request.POST)
        if form.is_valid():
            form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.USER_MANAGE,
                module='User Management',
                transaction_id=target_user.username,
                remarks=f'Admin reset password for {target_user.username}',
                request=request,
            )
            messages.success(request, f'Password updated for "{target_user.username}".')
            return redirect('accounts:user_list')
    else:
        form = AdminSetPasswordForm(target_user)
    return render(request, 'accounts/user_password_reset.html', {
        'form': form,
        'target_user': target_user,
    })


@admin_required
@require_POST
def user_toggle_active(request, pk):
    target_user = get_object_or_404(CustomUser, pk=pk)
    if target_user == request.user:
        messages.error(request, 'You cannot deactivate your own active Admin account.')
        return redirect('accounts:user_list')
    prev = target_user.is_active
    target_user.is_active = not target_user.is_active
    target_user.save(update_fields=['is_active'])
    log_activity(
        user=request.user,
        action=ActivityLog.Action.USER_MANAGE,
        module='User Management',
        transaction_id=target_user.username,
        previous_value={'is_active': prev},
        updated_value={'is_active': target_user.is_active},
        remarks=f'Toggled user active status to {target_user.is_active}',
        request=request,
    )
    status_word = 'activated' if target_user.is_active else 'deactivated'
    messages.success(request, f'User "{target_user.username}" has been {status_word}.')
    return redirect('accounts:user_list')


@admin_required
@require_POST
def user_delete(request, pk):
    next_url = get_safe_next_url(request)
    with transaction.atomic():
        target_user = get_object_or_404(CustomUser.objects.select_for_update(), pk=pk)
        if target_user == request.user:
            messages.error(request, 'You cannot delete your own active Admin account.')
            return redirect(next_url or 'accounts:user_list')
        if target_user.is_admin_role:
            other_active_admins = (
                CustomUser.objects.select_for_update()
                .filter(is_active=True)
                .filter(Q(is_superuser=True) | Q(role=CustomUser.Role.ADMIN))
                .exclude(pk=target_user.pk)
                .exists()
            )
            if not other_active_admins:
                messages.error(request, 'Cannot delete the last active Admin account.')
                return redirect(next_url or 'accounts:user_list')
        username = target_user.username
        role_label = target_user.role_display
        target_user.delete()
    log_activity(
        user=request.user,
        action=ActivityLog.Action.USER_MANAGE,
        module='User Management',
        transaction_id=username,
        previous_value={'username': username, 'role': role_label},
        remarks=f'Deleted user account {username} ({role_label})',
        request=request,
    )
    messages.success(request, f'User "{username}" deleted.')
    return redirect(next_url or 'accounts:user_list')


@viewer_or_admin_required
def profile_view(request):
    profile_form = UserProfileForm(instance=request.user)
    password_form = CustomPasswordChangeForm(user=request.user)

    if request.method == 'POST':
        action_type = request.POST.get('form_action')
        if action_type == 'update_profile':
            profile_form = UserProfileForm(request.POST, instance=request.user)
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, 'Profile details updated.')
                return redirect('accounts:profile')
        elif action_type == 'change_password':
            password_form = CustomPasswordChangeForm(user=request.user, data=request.POST)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                log_activity(
                    user=request.user,
                    action=ActivityLog.Action.USER_MANAGE,
                    module='Authentication',
                    transaction_id=request.user.username,
                    remarks='User changed own password',
                    request=request,
                )
                messages.success(request, 'Your password has been changed.')
                return redirect('accounts:profile')

    return render(request, 'accounts/profile.html', {
        'profile_form': profile_form,
        'password_form': password_form,
    })


@admin_required
def system_settings_view(request):
    setting_obj = SystemSetting.get_solo()
    if request.method == 'POST':
        prev = {
            'organization_name': setting_obj.organization_name,
            'enable_percentage_low_stock': setting_obj.enable_percentage_low_stock,
            'low_stock_percentage_threshold': setting_obj.low_stock_percentage_threshold,
            'default_minimum_stock_level': setting_obj.default_minimum_stock_level,
            'allow_viewer_shared_reports': setting_obj.allow_viewer_shared_reports,
        }
        form = SystemSettingForm(request.POST, instance=setting_obj)
        if form.is_valid():
            updated = form.save(commit=False)
            updated.updated_by = request.user
            updated.save()
            from inventory.models import InventoryItem
            InventoryItem.sync_all_low_stock_statuses()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.SETTINGS,
                module='Settings',
                previous_value=prev,
                updated_value={
                    'organization_name': updated.organization_name,
                    'enable_percentage_low_stock': updated.enable_percentage_low_stock,
                    'low_stock_percentage_threshold': updated.low_stock_percentage_threshold,
                    'default_minimum_stock_level': updated.default_minimum_stock_level,
                    'allow_viewer_shared_reports': updated.allow_viewer_shared_reports,
                },
                remarks='Updated system configuration',
                request=request,
            )
            messages.success(request, 'System settings saved successfully.')
            return redirect('accounts:settings')
    else:
        form = SystemSettingForm(instance=setting_obj)
    return render(request, 'accounts/settings.html', {'form': form, 'setting_obj': setting_obj})
