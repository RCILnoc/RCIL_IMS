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
from inventory.services import delete_inward_receipt, inspect_inward_receipt, record_inward_receipt
from inventory.utils import (
    claim_submission_token,
    get_page_size,
    get_safe_next_url,
    parse_date_param,
    parse_int_param,
)
from .forms import InwardInspectionForm, InwardReceiptForm, InwardReceiptUpdateForm
from .models import InwardReceipt


@viewer_or_admin_required
def receipt_list(request):
    q = request.GET.get('q', '').strip()
    inward_type = request.GET.get('inward_type', '').strip()
    division_id = request.GET.get('division', '').strip()
    category_id = request.GET.get('category', '').strip()
    status = request.GET.get('status', '').strip()
    accepted_only = request.GET.get('accepted_only', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    qs = InwardReceipt.objects.select_related(
        'inventory_item', 'item_category', 'receiving_division', 'department', 'received_by'
    ).all()

    if q:
        qs = qs.filter(
            Q(transaction_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(received_from__icontains=q)
            | Q(supplier_vendor__icontains=q)
            | Q(purchase_order_number__icontains=q)
            | Q(invoice_number__icontains=q)
        )
    if inward_type:
        qs = qs.filter(inward_type=inward_type)
    div_pk = parse_int_param(division_id)
    cat_pk = parse_int_param(category_id)
    start_d = parse_date_param(start_date)
    end_d = parse_date_param(end_date)
    if div_pk:
        qs = qs.filter(receiving_division_id=div_pk)
    if cat_pk:
        qs = qs.filter(item_category_id=cat_pk)
    if status:
        qs = qs.filter(inspection_status=status)
    if accepted_only == '1':
        qs = qs.filter(
            inspection_status__in=[
                InwardReceipt.InspectionStatus.APPROVED,
                InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
            ]
        )
    if start_d:
        qs = qs.filter(received_date__gte=start_d)
    if end_d:
        qs = qs.filter(received_date__lte=end_d)

    totals = qs.aggregate(
        total_records=Count('id'),
        total_received=Coalesce(Sum('quantity_received'), Value(0)),
        total_accepted=Coalesce(Sum('accepted_quantity'), Value(0)),
    )

    paginator = Paginator(qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'inward/receipt_list.html', {
        'page_obj': page_obj,
        'totals': totals,
        'divisions': Division.objects.filter(is_active=True),
        'categories': ItemCategory.objects.filter(is_active=True),
        'inward_types': InwardReceipt.InwardType.choices,
        'status_choices': InwardReceipt.InspectionStatus.choices,
        'filters': {
            'q': q,
            'inward_type': inward_type,
            'division': division_id,
            'category': category_id,
            'status': status,
            'accepted_only': accepted_only,
            'start_date': start_date,
            'end_date': end_date,
        },
    })


@admin_required
def receipt_create(request):
    if request.method == 'POST':
        if not claim_submission_token(request):
            messages.warning(request, 'Duplicate inward receipt submission prevented. Verify the inward register before retrying.')
            return redirect('inward:receipt_list')
        form = InwardReceiptForm(request.POST, request.FILES)
        new_serials = request.POST.getlist('new_serial_numbers')
        if form.is_valid():
            receipt = form.save(commit=False)
            try:
                record_inward_receipt(
                    receipt,
                    user=request.user,
                    request=request,
                    new_serial_numbers=new_serials,
                )
                messages.success(
                    request,
                    f'Inward receipt {receipt.transaction_id} recorded ({receipt.get_inspection_status_display()}).',
                )
                item = receipt.inventory_item
                if receipt.stock_posted and item.has_device_serials:
                    missing = max(0, item.expected_device_serial_count - item.device_serials.count())
                    if missing > 0:
                        messages.warning(
                            request,
                            f'{missing} new serialized unit(s) on {item.inventory_id} still need device serial numbers recorded.',
                        )
                return redirect('inward:receipt_detail', pk=receipt.pk)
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
                    'item_category': item.category_id,
                    'receiving_division': item.division_id,
                    'department': item.department_id,
                    'railway_line': item.railway_line_id,
                    'receiving_location': item.storage_location.name if item.storage_location else item.station_location,
                })
        form = InwardReceiptForm(initial=initial)

    return render(request, 'inward/receipt_form.html', {'form': form, 'mode': 'Record'})


@admin_required
def receipt_edit(request, pk):
    receipt = get_object_or_404(InwardReceipt.objects.select_related('inventory_item', 'receiving_division'), pk=pk)
    if request.method == 'POST':
        form = InwardReceiptUpdateForm(request.POST, request.FILES, instance=receipt)
        if form.is_valid():
            old_po = receipt.purchase_order_number
            old_qty = receipt.quantity_received
            updated = form.save(commit=False)
            if form.cleaned_data.get('remove_supporting_document') and 'supporting_document' not in form.changed_data:
                if updated.supporting_document:
                    updated.supporting_document.delete(save=False)
                updated.supporting_document = None
            updated.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Inward Inventory',
                inventory_id=updated.inventory_item.inventory_id,
                transaction_id=updated.transaction_id,
                previous_value={'purchase_order_number': old_po, 'quantity_received': old_qty},
                updated_value={'purchase_order_number': updated.purchase_order_number, 'quantity_received': updated.quantity_received},
                remarks=f'Updated inward receipt {updated.transaction_id}',
                request=request,
            )
            messages.success(request, f'Inward receipt {updated.transaction_id} updated successfully.')
            return redirect('inward:receipt_detail', pk=updated.pk)
    else:
        form = InwardReceiptUpdateForm(instance=receipt)
    return render(request, 'inward/receipt_form.html', {
        'form': form,
        'mode': 'Edit',
        'receipt': receipt,
    })


@viewer_or_admin_required
def receipt_detail(request, pk):
    receipt = get_object_or_404(
        InwardReceipt.objects.select_related(
            'inventory_item',
            'item_category',
            'source_division',
            'source_department',
            'receiving_division',
            'department',
            'railway_line',
            'received_by',
            'inspected_by',
        ),
        pk=pk,
    )
    can_inspect = (
        not receipt.stock_posted
        and receipt.inspection_status in (
            InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            InwardReceipt.InspectionStatus.RECEIVED,
        )
    )
    item = receipt.inventory_item
    missing_serials = 0
    if item.item_type == InventoryItem.ItemType.SERIALIZED and item.has_device_serials:
        missing_serials = max(0, item.expected_device_serial_count - item.device_serials.count())
    return render(request, 'inward/receipt_detail.html', {
        'receipt': receipt,
        'can_inspect': can_inspect,
        'missing_serials': missing_serials,
        'inspection_form': InwardInspectionForm(initial={'accepted_quantity': receipt.quantity_received}),
    })


@admin_required
@require_POST
def receipt_inspect(request, pk):
    form = InwardInspectionForm(request.POST)
    new_serials = request.POST.getlist('new_serial_numbers')
    if form.is_valid():
        try:
            receipt = inspect_inward_receipt(
                pk,
                inspection_status=form.cleaned_data['inspection_status'],
                accepted_quantity=form.cleaned_data.get('accepted_quantity') or 0,
                remarks=form.cleaned_data.get('remarks', ''),
                user=request.user,
                request=request,
                new_serial_numbers=new_serials,
            )
            messages.success(
                request,
                f'Inward receipt {receipt.transaction_id} updated to {receipt.get_inspection_status_display()}.',
            )
            item = receipt.inventory_item
            if receipt.stock_posted and item.has_device_serials:
                missing = max(0, item.expected_device_serial_count - item.device_serials.count())
                if missing > 0:
                    messages.warning(
                        request,
                        f'{missing} unit(s) on {item.inventory_id} still need device serial numbers recorded.',
                    )
        except ValidationError as exc:
            messages.error(request, '; '.join(exc.messages))
    else:
        messages.error(request, 'Invalid inspection form values.')
    return redirect('inward:receipt_detail', pk=pk)


@admin_required
@require_POST
def receipt_delete(request, pk):
    receipt = get_object_or_404(InwardReceipt, pk=pk)
    tx_id = receipt.transaction_id
    next_url = get_safe_next_url(request)
    try:
        delete_inward_receipt(pk, user=request.user, request=request)
        messages.success(request, f'Inward receipt {tx_id} deleted.')
        return redirect(next_url or 'inward:receipt_list')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        if next_url:
            return redirect(next_url)
        return redirect('inward:receipt_detail', pk=pk)
