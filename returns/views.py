from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required, viewer_or_admin_required
from audit.models import ActivityLog
from audit.services import log_activity
from divisions.models import Division
from inventory.models import InventoryItem, ItemCategory
from inventory.services import (
    delete_return_record,
    get_allowed_return_transitions,
    record_return_and_faulty,
    transition_return_repair_status,
)
from inventory.utils import (
    claim_submission_token,
    get_page_size,
    get_safe_next_url,
    parse_date_param,
    parse_int_param,
)
from outgoing.models import OutgoingIssue
from .forms import ReturnedFaultyForm, ReturnedFaultyUpdateForm, ReturnRepairTransitionForm
from .models import ReturnedFaultyItem


@viewer_or_admin_required
def return_list(request):
    q = request.GET.get('q', '').strip()
    division_id = request.GET.get('division', '').strip()
    category_id = request.GET.get('category', '').strip()
    reason = request.GET.get('reason', '').strip()
    repair_status = request.GET.get('repair_status', '').strip()
    bucket = request.GET.get('bucket', '').strip().upper()
    faulty_only = request.GET.get('faulty_only', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    qs = ReturnedFaultyItem.objects.select_related(
        'inventory_item', 'inventory_item__category', 'outgoing_issue', 'division', 'department', 'railway_line', 'received_by', 'inspected_by'
    ).all()

    if q:
        qs = qs.filter(
            Q(transaction_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(returned_by_name__icontains=q)
            | Q(employee_id__icontains=q)
            | Q(fault_description__icontains=q)
        )
    div_pk = parse_int_param(division_id)
    cat_pk = parse_int_param(category_id)
    start_d = parse_date_param(start_date)
    end_d = parse_date_param(end_date)
    if div_pk:
        qs = qs.filter(division_id=div_pk)
    if cat_pk:
        qs = qs.filter(inventory_item__category_id=cat_pk)
    if reason:
        qs = qs.filter(reason_for_return=reason)
    if repair_status:
        qs = qs.filter(repair_status=repair_status)
    if bucket == 'UNDER_REPAIR':
        qs = qs.filter(
            repair_status__in=[
                ReturnedFaultyItem.RepairStatus.UNDER_REPAIR,
                ReturnedFaultyItem.RepairStatus.SENT_TO_VENDOR,
            ]
        )
    elif bucket == 'FAULTY':
        qs = qs.filter(
            repair_status__in=[
                ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
                ReturnedFaultyItem.RepairStatus.BEYOND_REPAIR,
            ]
        )
    if faulty_only == '1':
        qs = qs.filter(
            repair_status__in=[
                ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
                ReturnedFaultyItem.RepairStatus.UNDER_REPAIR,
                ReturnedFaultyItem.RepairStatus.SENT_TO_VENDOR,
                ReturnedFaultyItem.RepairStatus.BEYOND_REPAIR,
            ]
        )
    if start_d:
        qs = qs.filter(return_date__gte=start_d)
    if end_d:
        qs = qs.filter(return_date__lte=end_d)

    totals = qs.aggregate(
        total_records=Count('id'),
        total_qty=Coalesce(Sum('returned_quantity'), Value(0)),
    )

    paginator = Paginator(qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'returns/return_list.html', {
        'page_obj': page_obj,
        'totals': totals,
        'divisions': Division.objects.filter(is_active=True),
        'categories': ItemCategory.objects.filter(is_active=True),
        'reason_choices': ReturnedFaultyItem.ReturnReason.choices,
        'repair_status_choices': ReturnedFaultyItem.RepairStatus.choices,
        'filters': {
            'q': q,
            'division': division_id,
            'category': category_id,
            'reason': reason,
            'repair_status': repair_status,
            'bucket': bucket,
            'faulty_only': faulty_only,
            'start_date': start_date,
            'end_date': end_date,
        },
    })


@admin_required
def return_create(request):
    if request.method == 'POST':
        if not claim_submission_token(request):
            messages.warning(request, 'Duplicate return submission prevented. Verify the returns list before retrying.')
            return redirect('returns:return_list')
        selected_serial_ids = request.POST.getlist('selected_device_serial_ids')
        form = ReturnedFaultyForm(request.POST, request.FILES)
        if form.is_valid():
            ret = form.save(commit=False)
            try:
                record_return_and_faulty(
                    ret,
                    user=request.user,
                    request=request,
                    selected_device_serial_ids=selected_serial_ids,
                )
                messages.success(
                    request,
                    f'Return {ret.transaction_id} recorded and placed in Returned/Inspection stock.',
                )
                return redirect('returns:return_detail', pk=ret.pk)
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        initial = {}
        out_pk = request.GET.get('outgoing')
        item_pk = request.GET.get('item')
        if out_pk and out_pk.isdigit():
            issue = OutgoingIssue.objects.select_related('inventory_item').filter(pk=out_pk).first()
            if issue:
                initial.update({
                    'outgoing_issue': issue.pk,
                    'inventory_item': issue.inventory_item_id,
                    'serial_number': issue.serial_number or '',
                    'return_source': ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
                    'returned_quantity': issue.remaining_quantity or 1,
                    'returned_by_name': issue.recipient_name,
                    'employee_id': issue.employee_id,
                    'email': issue.email,
                    'division': issue.division_id,
                    'department': issue.department_id,
                    'railway_line': issue.railway_line_id,
                    'station_location': issue.station_location,
                    'original_issue_date': issue.issue_date,
                })
        elif item_pk and item_pk.isdigit():
            item = InventoryItem.objects.filter(pk=item_pk).first()
            if item:
                initial.update({
                    'inventory_item': item.pk,
                    'division': item.division_id,
                    'department': item.department_id,
                    'railway_line': item.railway_line_id,
                    'station_location': item.station_location,
                })
        form = ReturnedFaultyForm(initial=initial)

    return render(request, 'returns/return_form.html', {'form': form, 'mode': 'Record'})


@admin_required
def return_edit(request, pk):
    ret = get_object_or_404(ReturnedFaultyItem.objects.select_related('inventory_item', 'division'), pk=pk)
    if request.method == 'POST':
        form = ReturnedFaultyUpdateForm(request.POST, request.FILES, instance=ret)
        if form.is_valid():
            old_reason = ret.reason_for_return
            updated = form.save(commit=False)
            if form.cleaned_data.get('remove_supporting_document') and 'supporting_document' not in form.changed_data:
                if updated.supporting_document:
                    updated.supporting_document.delete(save=False)
                updated.supporting_document = None
            updated.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Returned / Faulty Inventory',
                inventory_id=updated.inventory_item.inventory_id,
                transaction_id=updated.transaction_id,
                previous_value={'reason_for_return': old_reason},
                updated_value={'reason_for_return': updated.reason_for_return, 'returned_by_name': updated.returned_by_name},
                remarks=f'Updated return record {updated.transaction_id}',
                request=request,
            )
            messages.success(request, f'Return record {updated.transaction_id} updated successfully.')
            return redirect('returns:return_detail', pk=updated.pk)
    else:
        form = ReturnedFaultyUpdateForm(instance=ret)
    return render(request, 'returns/return_form.html', {
        'form': form,
        'mode': 'Edit',
        'ret': ret,
    })


@viewer_or_admin_required
def return_detail(request, pk):
    ret = get_object_or_404(
        ReturnedFaultyItem.objects.select_related(
            'inventory_item', 'outgoing_issue', 'division', 'department', 'railway_line', 'received_by', 'inspected_by'
        ),
        pk=pk,
    )
    allowed_next = get_allowed_return_transitions(ret.repair_status)
    transition_form = ReturnRepairTransitionForm(ret.repair_status) if allowed_next else None
    return render(request, 'returns/return_detail.html', {
        'ret': ret,
        'allowed_next': allowed_next,
        'transition_form': transition_form,
    })


@admin_required
@require_POST
def return_transition(request, pk):
    ret = get_object_or_404(ReturnedFaultyItem, pk=pk)
    old_status = ret.repair_status
    form = ReturnRepairTransitionForm(ret.repair_status, request.POST)
    if form.is_valid():
        try:
            updated = transition_return_repair_status(
                pk,
                new_status=form.cleaned_data['new_status'],
                inspection_remarks=form.cleaned_data['inspection_remarks'],
                final_remarks=form.cleaned_data.get('final_remarks', ''),
                user=request.user,
                request=request,
            )
            restored_statuses = (
                ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
                ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
            )
            if updated.repair_status in restored_statuses and old_status not in restored_statuses:
                messages.success(
                    request,
                    f'Return {updated.transaction_id} updated to {updated.get_repair_status_display()} — {updated.returned_quantity} unit(s) restored to Available Inventory.',
                )
            else:
                messages.success(
                    request,
                    f'Return {updated.transaction_id} updated to {updated.get_repair_status_display()}.',
                )
        except ValidationError as exc:
            messages.error(request, '; '.join(exc.messages))
    else:
        messages.error(request, 'Please select a valid next status and enter inspection remarks.')
    return redirect('returns:return_detail', pk=pk)


@admin_required
@require_POST
def return_delete(request, pk):
    ret = get_object_or_404(ReturnedFaultyItem, pk=pk)
    tx_id = ret.transaction_id
    next_url = get_safe_next_url(request)
    try:
        delete_return_record(pk, user=request.user, request=request)
        messages.success(request, f'Return record {tx_id} deleted.')
        return redirect(next_url or 'returns:return_list')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        if next_url:
            return redirect(next_url)
        return redirect('returns:return_detail', pk=pk)
