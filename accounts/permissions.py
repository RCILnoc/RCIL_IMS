from functools import wraps
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied


class AdminRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Restricts CBV access strictly to users with Admin role (returns 403 for Viewers)."""

    raise_exception = True

    def test_func(self):
        return self.request.user.is_authenticated and self.request.user.is_admin_role


class ViewerOrAdminRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Allows authenticated Admin and Viewer users to read authorized resources."""

    raise_exception = True

    def test_func(self):
        user = self.request.user
        return user.is_authenticated and (user.is_admin_role or user.is_viewer_role)


def admin_required(view_func):
    """Decorator enforcing Admin role at backend view level."""

    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_admin_role:
            raise PermissionDenied('Administrator privileges are required to perform this action.')
        return view_func(request, *args, **kwargs)

    return _wrapped


def viewer_or_admin_required(view_func):
    """Decorator requiring authenticated Admin or Viewer role."""

    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not (request.user.is_admin_role or request.user.is_viewer_role):
            raise PermissionDenied('Valid inventory role is required.')
        return view_func(request, *args, **kwargs)

    return _wrapped
