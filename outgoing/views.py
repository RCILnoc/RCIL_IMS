from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required, viewer_or_admin_required
from audit.models import ActivityLog
from audit.services import log_activity
from departments.models import Department
from divisions.models import Division
from inventory.models import InventoryItem, ItemCategory
from inventory.services import cancel_outgoing_issue, delete_outgoing_issue, issue_outgoing_inventory
from inventory.utils import (
    claim_submission_token,
    get_page_size,
    get_safe_next_url,
    parse_date_param,
    parse_int_param,
)
from .forms import OutgoingIssueForm, OutgoingIssueUpdateForm
from .models import OutgoingIssue


@viewer_or_admin_required
def issue_list(request):
    q = request.GET.get('q', '').strip()
    division_id = request.GET.get('division', '').strip()
    department_id = request.GET.get('department', '').strip()
    category_id = request.GET.get('category', '').strip()
    status = request.GET.get('status', '').strip()
    pending_only = request.GET.get('pending', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    today = timezone.localdate()
    qs = OutgoingIssue.objects.select_related(
        'inventory_item', 'inventory_item__category', 'division', 'department', 'railway_line', 'issued_by'
    ).all()

    if q:
        qs = qs.filter(
            Q(transaction_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(recipient_name__icontains=q)
            | Q(employee_id__icontains=q)
            | Q(email__icontains=q)
        )
    div_pk = parse_int_param(division_id)
    dept_pk = parse_int_param(department_id)
    cat_pk = parse_int_param(category_id)
    start_d = parse_date_param(start_date)
    end_d = parse_date_param(end_date)

    if div_pk:
        qs = qs.filter(division_id=div_pk)
    if dept_pk:
        qs = qs.filter(department_id=dept_pk)
    if cat_pk:
        qs = qs.filter(inventory_item__category_id=cat_pk)
    if status == OutgoingIssue.Status.OVERDUE:
        qs = qs.filter(
            expected_return_date__lt=today,
            quantity_returned__lt=F('quantity_issued'),
        ).exclude(status__in=[OutgoingIssue.Status.FULLY_RETURNED, OutgoingIssue.Status.CANCELLED])
    elif status:
        qs = qs.filter(status=status)
    if pending_only == '1':
        qs = qs.filter(quantity_returned__lt=F('quantity_issued')).exclude(
            status__in=[OutgoingIssue.Status.FULLY_RETURNED, OutgoingIssue.Status.CANCELLED]
        )
    if start_d:
        qs = qs.filter(issue_date__gte=start_d)
    if end_d:
        qs = qs.filter(issue_date__lte=end_d)

    overdue_count = OutgoingIssue.objects.filter(
        expected_return_date__lt=today,
        quantity_returned__lt=F('quantity_issued'),
    ).exclude(status__in=[OutgoingIssue.Status.FULLY_RETURNED, OutgoingIssue.Status.CANCELLED]).count()

    totals = qs.aggregate(
        total_records=Count('id'),
        total_issued=Coalesce(Sum('quantity_issued'), Value(0)),
        total_returned=Coalesce(Sum('quantity_returned'), Value(0)),
    )
    active_in_field = (
        qs.exclude(status=OutgoingIssue.Status.CANCELLED)
        .aggregate(val=Coalesce(Sum(F('quantity_issued') - F('quantity_returned')), Value(0)))['val']
    )
    totals['active_in_field'] = max(0, active_in_field)

    paginator = Paginator(qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'outgoing/issue_list.html', {
        'page_obj': page_obj,
        'totals': totals,
        'overdue_count': overdue_count,
        'divisions': Division.objects.filter(is_active=True),
        'departments': Department.objects.filter(is_active=True),
        'categories': ItemCategory.objects.filter(is_active=True),
        'status_choices': OutgoingIssue.Status.choices,
        'filters': {
            'q': q,
            'division': division_id,
            'department': department_id,
            'category': category_id,
            'status': status,
            'pending': pending_only,
            'start_date': start_date,
            'end_date': end_date,
        },
    })


@admin_required
def issue_create(request):
    if request.method == 'POST':
        if not claim_submission_token(request):
            messages.warning(request, 'Duplicate outgoing issue submission prevented. Verify the issue list before retrying.')
            return redirect('outgoing:issue_list')
        selected_serial_ids = request.POST.getlist('selected_device_serial_ids')
        new_serials = request.POST.getlist('new_serial_numbers')
        form = OutgoingIssueForm(
            request.POST,
            request.FILES,
            selected_device_serial_ids=selected_serial_ids,
            new_serial_numbers=new_serials,
        )
        if form.is_valid():
            issue = form.save(commit=False)
            try:
                issue_outgoing_inventory(
                    issue,
                    user=request.user,
                    request=request,
                    selected_device_serial_ids=selected_serial_ids,
                    new_serial_numbers=new_serials,
                )
                messages.success(
                    request,
                    f'Issued {issue.quantity_issued} unit(s) under {issue.transaction_id} to {issue.recipient_name}.',
                )
                return redirect('outgoing:issue_detail', pk=issue.pk)
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        initial = {}
        item_pk = request.GET.get('item')
        if item_pk and item_pk.isdigit():
            item = InventoryItem.objects.filter(pk=item_pk).first()
            if item:
                initial.update({
                    'inventory_item': item.pk,
                    'serial_number': item.serial_number or '',
                    'division': item.division_id,
                    'department': item.department_id,
                    'railway_line': item.railway_line_id,
                    'station_location': item.station_location,
                    'quantity_issued': 1,
                })
        form = OutgoingIssueForm(initial=initial)

    return render(request, 'outgoing/issue_form.html', {'form': form, 'mode': 'Issue'})


@admin_required
def issue_edit(request, pk):
    issue = get_object_or_404(OutgoingIssue.objects.select_related('inventory_item', 'division'), pk=pk)
    if request.method == 'POST':
        form = OutgoingIssueUpdateForm(request.POST, request.FILES, instance=issue)
        if form.is_valid():
            old_rec = issue.recipient_name
            old_status = issue.status
            updated = form.save(commit=False)
            if form.cleaned_data.get('remove_delivery_challan_document') and 'delivery_challan_document' not in form.changed_data:
                if updated.delivery_challan_document:
                    updated.delivery_challan_document.delete(save=False)
                updated.delivery_challan_document = None
            updated.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Outgoing Inventory',
                inventory_id=updated.inventory_item.inventory_id,
                transaction_id=updated.transaction_id,
                previous_value={'recipient_name': old_rec, 'status': old_status},
                updated_value={'recipient_name': updated.recipient_name, 'status': updated.status},
                remarks=f'Updated outgoing issue {updated.transaction_id}',
                request=request,
            )
            messages.success(request, f'Outgoing issue {updated.transaction_id} updated successfully.')
            return redirect('outgoing:issue_detail', pk=updated.pk)
    else:
        form = OutgoingIssueUpdateForm(instance=issue)
    return render(request, 'outgoing/issue_form.html', {
        'form': form,
        'mode': 'Edit',
        'issue': issue,
    })


@viewer_or_admin_required
def issue_detail(request, pk):
    issue = get_object_or_404(
        OutgoingIssue.objects.select_related(
            'inventory_item', 'division', 'department', 'railway_line', 'issued_by'
        ),
        pk=pk,
    )
    returns = issue.return_records.select_related('received_by', 'inspected_by').all()
    return render(request, 'outgoing/issue_detail.html', {
        'issue': issue,
        'returns': returns,
    })


@admin_required
@require_POST
def issue_mark_in_use(request, pk):
    with transaction.atomic():
        issue = get_object_or_404(OutgoingIssue.objects.select_for_update(), pk=pk)
        if issue.status == OutgoingIssue.Status.ISSUED:
            old = issue.status
            issue.status = OutgoingIssue.Status.IN_USE
            issue.save(update_fields=['status', 'updated_at'])
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Outgoing Inventory',
                inventory_id=issue.inventory_item.inventory_id,
                transaction_id=issue.transaction_id,
                previous_value={'status': old},
                updated_value={'status': issue.status},
                remarks='Marked issued inventory as In Use',
                request=request,
            )
            messages.success(request, f'{issue.transaction_id} marked as In Use.')
    return redirect('outgoing:issue_detail', pk=pk)


@admin_required
@require_POST
def issue_cancel(request, pk):
    reason = request.POST.get('reason', '').strip()
    try:
        cancel_outgoing_issue(pk, user=request.user, reason=reason, request=request)
        messages.success(request, 'Outgoing issue cancelled and available stock restored.')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('outgoing:issue_detail', pk=pk)


@admin_required
@require_POST
def issue_delete(request, pk):
    issue = get_object_or_404(OutgoingIssue, pk=pk)
    tx_id = issue.transaction_id
    next_url = get_safe_next_url(request)
    try:
        delete_outgoing_issue(pk, user=request.user, request=request)
        messages.success(request, f'Outgoing issue {tx_id} deleted.')
        return redirect(next_url or 'outgoing:issue_list')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        if next_url:
            return redirect(next_url)
        return redirect('outgoing:issue_detail', pk=pk)


@viewer_or_admin_required
def employee_issue_records(request):
    q = request.GET.get('q', '').strip()
    today = timezone.localdate()
    qs = OutgoingIssue.objects.exclude(status=OutgoingIssue.Status.CANCELLED)

    if q:
        qs = qs.filter(
            Q(employee_id__icontains=q)
            | Q(recipient_name__icontains=q)
            | Q(email__icontains=q)
            | Q(designation__icontains=q)
        )

    employees = (
        qs.values('employee_id', 'recipient_name', 'email', 'designation', 'department__department_name', 'division__division_name')
        .annotate(
            total_issues=Count('id'),
            total_qty_issued=Coalesce(Sum('quantity_issued'), Value(0)),
            total_qty_returned=Coalesce(Sum('quantity_returned'), Value(0)),
            overdue_count=Count(
                'id',
                filter=Q(
                    expected_return_date__lt=today,
                    quantity_returned__lt=F('quantity_issued'),
                ),
            ),
        )
        .order_by('-total_qty_issued', 'recipient_name')
    )

    paginator = Paginator(employees, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'outgoing/employee_records.html', {
        'employees': page_obj,
        'page_obj': page_obj,
        'q': q,
    })


@viewer_or_admin_required
def outgoing_info_api(request):
    issue_id = request.GET.get('issue_id', '').strip()
    if not issue_id or not issue_id.isdigit():
        return JsonResponse({'error': 'Invalid issue_id'}, status=400)
    issue = (
        OutgoingIssue.objects.select_related('inventory_item', 'division', 'department', 'railway_line')
        .filter(pk=int(issue_id))
        .first()
    )
    if not issue:
        return JsonResponse({'error': 'Issue not found'}, status=404)
    assigned_serials = list(
        issue.assigned_device_serials.filter(status='ISSUED')
        .order_by('unit_index', 'id')
        .values('id', 'unit_index', 'serial_number', 'device_serial_number')
    )
    return JsonResponse({
        'id': issue.pk,
        'transaction_id': issue.transaction_id,
        'inventory_item_id': issue.inventory_item_id,
        'remaining_quantity': issue.remaining_quantity,
        'returned_by_name': issue.recipient_name,
        'employee_id': issue.employee_id,
        'email': issue.email,
        'division_id': issue.division_id,
        'department_id': issue.department_id,
        'railway_line_id': issue.railway_line_id or '',
        'station_location': issue.station_location,
        'serial_number': issue.serial_number or '',
        'assigned_device_serials': assigned_serials,
        'issue_date': str(issue.issue_date),
    })
