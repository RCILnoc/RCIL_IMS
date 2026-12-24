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
    approve_inter_division_transfer,
    create_inter_division_transfer,
    delete_inter_division_transfer,
    dispatch_inter_division_transfer,
    receive_inter_division_transfer,
    reject_or_cancel_transfer,
)
from inventory.utils import (
    claim_submission_token,
    get_page_size,
    get_safe_next_url,
    parse_date_param,
    parse_int_param,
)
from .forms import InterDivisionTransferForm, InterDivisionTransferUpdateForm
from .models import InterDivisionTransfer


@viewer_or_admin_required
def transfer_list(request):
    q = request.GET.get('q', '').strip()
    division_id = request.GET.get('division', '').strip()
    category_id = request.GET.get('category', '').strip()
    status = request.GET.get('status', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    qs = InterDivisionTransfer.objects.select_related(
        'inventory_item',
        'inventory_item__category',
        'destination_inventory_item',
        'sending_division',
        'receiving_division',
        'sending_department',
        'receiving_department',
        'authorized_by',
        'received_by',
    ).all()

    if q:
        qs = qs.filter(
            Q(transfer_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(transfer_reason__icontains=q)
        )
    div_pk = parse_int_param(division_id)
    cat_pk = parse_int_param(category_id)
    start_d = parse_date_param(start_date)
    end_d = parse_date_param(end_date)
    if div_pk:
        qs = qs.filter(Q(sending_division_id=div_pk) | Q(receiving_division_id=div_pk))
    if cat_pk:
        qs = qs.filter(inventory_item__category_id=cat_pk)
    if status:
        qs = qs.filter(status=status)
    if start_d:
        qs = qs.filter(transfer_date__gte=start_d)
    if end_d:
        qs = qs.filter(transfer_date__lte=end_d)

    totals = qs.aggregate(
        total_records=Count('id'),
        total_qty=Coalesce(Sum('quantity_transferred'), Value(0)),
    )

    paginator = Paginator(qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'transfers/transfer_list.html', {
        'page_obj': page_obj,
        'totals': totals,
        'divisions': Division.objects.filter(is_active=True),
        'categories': ItemCategory.objects.filter(is_active=True),
        'status_choices': InterDivisionTransfer.Status.choices,
        'filters': {
            'q': q,
            'division': division_id,
            'category': category_id,
            'status': status,
            'start_date': start_date,
            'end_date': end_date,
        },
    })


@admin_required
def transfer_create(request):
    if request.method == 'POST':
        if not claim_submission_token(request):
            messages.warning(request, 'Duplicate transfer submission prevented. Verify the transfers list before retrying.')
            return redirect('transfers:transfer_list')
        selected_serial_ids = request.POST.getlist('selected_device_serial_ids')
        form = InterDivisionTransferForm(
            request.POST,
            request.FILES,
            selected_device_serial_ids=selected_serial_ids,
        )
        if form.is_valid():
            transfer = form.save(commit=False)
            try:
                create_inter_division_transfer(
                    transfer,
                    user=request.user,
                    request=request,
                    selected_device_serial_ids=selected_serial_ids,
                )
                messages.success(request, f'Transfer request {transfer.transfer_id} created (Pending Approval).')
                return redirect('transfers:transfer_detail', pk=transfer.pk)
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        initial = {}
        item_pk = request.GET.get('item')
        if item_pk and item_pk.isdigit():
            item = InventoryItem.objects.select_related('storage_location').filter(pk=item_pk).first()
            if item:
                initial.update({
                    'inventory_item': item.pk,
                    'sending_division': item.division_id,
                    'sending_department': item.department_id,
                    'sending_location': item.storage_location.name if item.storage_location else item.station_location,
                    'quantity_transferred': 1,
                })
        form = InterDivisionTransferForm(initial=initial)

    return render(request, 'transfers/transfer_form.html', {'form': form, 'mode': 'Initiate'})


@admin_required
def transfer_edit(request, pk):
    transfer = get_object_or_404(
        InterDivisionTransfer.objects.select_related('inventory_item', 'sending_division', 'receiving_division'),
        pk=pk,
    )
    if request.method == 'POST':
        form = InterDivisionTransferUpdateForm(request.POST, request.FILES, instance=transfer)
        if form.is_valid():
            old_reason = transfer.transfer_reason
            updated = form.save(commit=False)
            if form.cleaned_data.get('remove_str_document') and 'str_document' not in form.changed_data:
                if updated.str_document:
                    updated.str_document.delete(save=False)
                updated.str_document = None
            updated.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Inter-Division Transfer',
                inventory_id=updated.inventory_item.inventory_id,
                transaction_id=updated.transfer_id,
                previous_value={'transfer_reason': old_reason},
                updated_value={'transfer_reason': updated.transfer_reason, 'receiving_location': updated.receiving_location},
                remarks=f'Updated transfer {updated.transfer_id}',
                request=request,
            )
            messages.success(request, f'Transfer {updated.transfer_id} updated successfully.')
            return redirect('transfers:transfer_detail', pk=updated.pk)
    else:
        form = InterDivisionTransferUpdateForm(instance=transfer)
    return render(request, 'transfers/transfer_form.html', {
        'form': form,
        'mode': 'Edit',
        'transfer': transfer,
    })


@viewer_or_admin_required
def transfer_detail(request, pk):
    transfer = get_object_or_404(
        InterDivisionTransfer.objects.select_related(
            'inventory_item',
            'destination_inventory_item',
            'sending_division',
            'receiving_division',
            'sending_department',
            'receiving_department',
            'receiving_storage_location',
            'authorized_by',
            'dispatched_by',
            'received_by',
            'created_by',
        ),
        pk=pk,
    )
    return render(request, 'transfers/transfer_detail.html', {'transfer': transfer})


@admin_required
@require_POST
def transfer_approve(request, pk):
    try:
        t = approve_inter_division_transfer(pk, user=request.user, request=request)
        messages.success(request, f'Transfer {t.transfer_id} approved for dispatch.')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('transfers:transfer_detail', pk=pk)


@admin_required
@require_POST
def transfer_dispatch(request, pk):
    remarks = request.POST.get('dispatch_remarks', '').strip()
    try:
        t = dispatch_inter_division_transfer(pk, dispatch_remarks=remarks, user=request.user, request=request)
        messages.success(
            request,
            f'Transfer {t.transfer_id} dispatched. {t.quantity_transferred} unit(s) moved to In Transit.',
        )
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('transfers:transfer_detail', pk=pk)


@admin_required
@require_POST
def transfer_receive(request, pk):
    remarks = request.POST.get('receiving_remarks', '').strip()
    try:
        t = receive_inter_division_transfer(pk, receiving_remarks=remarks, user=request.user, request=request)
        messages.success(
            request,
            f'Transfer {t.transfer_id} confirmed received by {t.receiving_division.division_name}.',
        )
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('transfers:transfer_detail', pk=pk)


@admin_required
@require_POST
def transfer_cancel_reject(request, pk):
    new_status = request.POST.get('new_status', InterDivisionTransfer.Status.CANCELLED)
    remarks = request.POST.get('remarks', '').strip()
    try:
        t = reject_or_cancel_transfer(pk, new_status=new_status, remarks=remarks, user=request.user, request=request)
        messages.success(request, f'Transfer {t.transfer_id} marked as {t.get_status_display()}.')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('transfers:transfer_detail', pk=pk)


@admin_required
@require_POST
def transfer_delete(request, pk):
    transfer = get_object_or_404(InterDivisionTransfer, pk=pk)
    trf_id = transfer.transfer_id
    next_url = get_safe_next_url(request)
    try:
        delete_inter_division_transfer(pk, user=request.user, request=request)
        messages.success(request, f'Transfer {trf_id} deleted.')
        return redirect(next_url or 'transfers:transfer_list')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        if next_url:
            return redirect(next_url)
        return redirect('transfers:transfer_detail', pk=pk)
