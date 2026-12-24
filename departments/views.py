from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, ProtectedError, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required, viewer_or_admin_required
from audit.models import ActivityLog
from audit.services import log_activity
from divisions.models import Division
from inventory.models import InventoryItem, ItemCategory
from inventory.utils import get_page_size, get_safe_next_url, invalidate_dashboard_cache, parse_int_param
from .forms import DepartmentForm
from .models import Department


def _annotate_department_metrics(queryset):
    return queryset.annotate(
        total_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
        available_qty=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
        issued_qty=Coalesce(Sum('inventory_items__issued_quantity'), Value(0)),
        faulty_qty=Coalesce(Sum('inventory_items__faulty_quantity'), Value(0)),
        returned_qty=Coalesce(Sum('inventory_items__returned_inspection_quantity'), Value(0)),
        under_repair_qty=Coalesce(Sum('inventory_items__under_repair_quantity'), Value(0)),
        item_count=Count('inventory_items', distinct=True),
    )


@viewer_or_admin_required
def department_list(request):
    q = request.GET.get('q', '').strip()
    division_id = request.GET.get('division', '').strip()
    qs = _annotate_department_metrics(Department.objects.select_related('division').all())

    if q:
        qs = qs.filter(
            Q(department_name__icontains=q)
            | Q(department_code__icontains=q)
            | Q(in_charge__icontains=q)
            | Q(division__division_name__icontains=q)
        )
    div_pk = parse_int_param(division_id)
    if div_pk:
        qs = qs.filter(division_id=div_pk)

    qs = qs.order_by('division__division_name', 'department_name', 'id')
    paginator = Paginator(qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'departments/department_list.html', {
        'departments': page_obj,
        'page_obj': page_obj,
        'divisions': Division.objects.filter(is_active=True),
        'q': q,
        'division_id': division_id,
    })


@admin_required
def department_create(request):
    if request.method == 'POST':
        form = DepartmentForm(request.POST)
        if form.is_valid():
            dept = form.save()
            invalidate_dashboard_cache()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.CREATE,
                module='Departments',
                transaction_id=dept.department_code,
                updated_value={'department_name': dept.department_name, 'division': dept.division.division_code},
                remarks=f'Created department {dept}',
                request=request,
            )
            messages.success(request, f'Department "{dept.department_name}" created under {dept.division.division_name}.')
            return redirect('departments:department_list')
    else:
        initial = {}
        if request.GET.get('division'):
            initial['division'] = request.GET.get('division')
        form = DepartmentForm(initial=initial)
    return render(request, 'departments/department_form.html', {'form': form, 'mode': 'Create'})


@admin_required
def department_edit(request, pk):
    dept = get_object_or_404(Department, pk=pk)
    if request.method == 'POST':
        old = {'department_name': dept.department_name, 'in_charge': dept.in_charge}
        form = DepartmentForm(request.POST, instance=dept)
        if form.is_valid():
            dept = form.save()
            invalidate_dashboard_cache()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Departments',
                transaction_id=dept.department_code,
                previous_value=old,
                updated_value={'department_name': dept.department_name, 'in_charge': dept.in_charge},
                remarks=f'Updated department {dept}',
                request=request,
            )
            messages.success(request, f'Department "{dept.department_name}" updated.')
            return redirect('departments:department_detail', pk=dept.pk)
    else:
        form = DepartmentForm(instance=dept)
    return render(request, 'departments/department_form.html', {'form': form, 'mode': 'Edit', 'department': dept})


@admin_required
@require_POST
def department_delete(request, pk):
    dept = get_object_or_404(Department, pk=pk)
    dept_name = dept.department_name
    dept_code = dept.department_code
    next_url = get_safe_next_url(request)
    try:
        dept.delete()
        invalidate_dashboard_cache()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CANCEL,
            module='Departments',
            transaction_id=dept_code,
            previous_value={'department_name': dept_name, 'department_code': dept_code},
            remarks=f'Deleted department {dept_name} ({dept_code})',
            request=request,
        )
        messages.success(request, f'Department "{dept_name}" deleted.')
        return redirect(next_url or 'departments:department_list')
    except ProtectedError:
        messages.error(
            request,
            f'Cannot delete department "{dept_name}" because inventory items or transactions are linked to it. Edit it to Inactive instead.',
        )
        if next_url:
            return redirect(next_url)
        return redirect('departments:department_detail', pk=pk)


@viewer_or_admin_required
def department_detail(request, pk):
    department = get_object_or_404(
        _annotate_department_metrics(Department.objects.select_related('division')),
        pk=pk,
    )
    status = request.GET.get('status', '').strip()
    category_id = request.GET.get('category', '').strip()
    q = request.GET.get('q', '').strip()
    items_qs = InventoryItem.objects.filter(department=department).select_related(
        'category', 'railway_line', 'storage_location'
    )
    if status:
        items_qs = items_qs.filter(inventory_status=status)
    cat_pk = parse_int_param(category_id)
    if cat_pk:
        items_qs = items_qs.filter(category_id=cat_pk)
    if q:
        items_qs = items_qs.filter(
            Q(inventory_id__icontains=q) | Q(item_name__icontains=q) | Q(serial_number__icontains=q)
        )

    paginator = Paginator(items_qs.order_by('inventory_id'), get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'departments/department_detail.html', {
        'department': department,
        'page_obj': page_obj,
        'categories': ItemCategory.objects.filter(is_active=True),
        'status_choices': InventoryItem.Status.choices,
        'status': status,
        'category_id': category_id,
        'q': q,
    })
