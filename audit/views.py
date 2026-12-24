from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required
from inventory.utils import date_range_bounds, get_page_size, get_safe_next_url
from .models import ActivityLog
from .services import log_activity


@admin_required
def log_list(request):
    q = request.GET.get('q', '').strip()
    action = request.GET.get('action', '').strip()
    module = request.GET.get('module', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    qs = ActivityLog.objects.select_related('user').all()
    if q:
        qs = qs.filter(
            Q(username__icontains=q)
            | Q(inventory_id__icontains=q)
            | Q(transaction_id__icontains=q)
            | Q(remarks__icontains=q)
            | Q(module__icontains=q)
        )
    if action:
        qs = qs.filter(action=action)
    if module:
        qs = qs.filter(module=module)
    start_dt, end_dt_excl = date_range_bounds(start_date, end_date)
    if start_dt:
        qs = qs.filter(created_at__gte=start_dt)
    if end_dt_excl:
        qs = qs.filter(created_at__lt=end_dt_excl)

    modules = ActivityLog.objects.order_by().values_list('module', flat=True).distinct().order_by('module')
    paginator = Paginator(qs, get_page_size(35))
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'audit/log_list.html', {
        'page_obj': page_obj,
        'action_choices': ActivityLog.Action.choices,
        'modules': modules,
        'filters': {
            'q': q,
            'action': action,
            'module': module,
            'start_date': start_date,
            'end_date': end_date,
        },
    })


@admin_required
@require_POST
def log_delete(request, pk):
    raise PermissionDenied('Immutable audit logs cannot be deleted.')
