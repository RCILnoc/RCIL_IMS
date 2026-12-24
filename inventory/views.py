from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, ProtectedError, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required, viewer_or_admin_required
from audit.models import ActivityLog
from audit.services import log_activity
from departments.models import Department
from divisions.models import City, Division
from railway_lines.models import RailwayLine
from .forms import (
    DeviceSerialEntryForm,
    InventoryItemCreateForm,
    InventoryItemUpdateForm,
    ItemCategoryForm,
    StockAdjustmentForm,
    WarrantyInvoiceForm,
)
from .models import InventoryAttachment, InventoryDeviceSerial, InventoryItem, ItemCategory, StockLedger
from .services import (
    _create_ledger_entry,
    _snapshot_buckets,
    create_inventory_item_with_stock,
    delete_inventory_item,
    save_device_serial_numbers,
    update_inventory_item_with_stock,
)
from .utils import (
    ALLOWED_ATTACHMENT_EXTENSIONS,
    claim_submission_token,
    get_page_size,
    get_safe_next_url,
    invalidate_dashboard_cache,
    parse_int_param,
    validate_document_file,
)


def _render_inventory_workspace(request, default_tab='items'):
    active_tab = request.GET.get('tab', default_tab).strip()
    if active_tab not in ('items', 'categories'):
        active_tab = default_tab

    # Inventory Item filters
    q = request.GET.get('q', '').strip() if active_tab == 'items' else request.GET.get('item_q', '').strip()
    division_id = request.GET.get('division', '').strip()
    city_id = request.GET.get('city', '').strip()
    department_id = request.GET.get('department', '').strip()
    category_id = request.GET.get('category', '').strip()
    line_id = request.GET.get('railway_line', '').strip()
    item_type = request.GET.get('item_type', '').strip()
    status = request.GET.get('status', '').strip()
    low_stock = request.GET.get('low_stock', '').strip()
    faulty_repair = request.GET.get('faulty_repair', '').strip()
    has_available = request.GET.get('has_available', '').strip()
    has_issued = request.GET.get('has_issued', '').strip()
    sort = request.GET.get('sort', '-updated_at').strip()

    allowed_sorts = {
        'inventory_id', '-inventory_id',
        'item_name', '-item_name',
        'available_quantity', '-available_quantity',
        'total_quantity', '-total_quantity',
        'created_at', '-created_at',
        'updated_at', '-updated_at',
    }
    if sort not in allowed_sorts:
        sort = '-updated_at'

    qs = InventoryItem.objects.select_related(
        'category', 'division', 'division__city', 'department', 'railway_line', 'storage_location'
    ).all()

    if q:
        qs = qs.filter(
            Q(inventory_id__icontains=q)
            | Q(item_name__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(device_serial_number__icontains=q)
            | Q(master_serial_number__icontains=q)
            | Q(
                pk__in=InventoryDeviceSerial.objects.filter(
                    Q(serial_number__icontains=q) | Q(device_serial_number__icontains=q)
                ).values('inventory_item_id')
            )
            | Q(vendor_name__icontains=q)
            | Q(purchase_order_number__icontains=q)
            | Q(part_number__icontains=q)
            | Q(manufacturer__icontains=q)
            | Q(model_number__icontains=q)
            | Q(category__name__icontains=q)
            | Q(division__division_name__icontains=q)
            | Q(division__city__name__icontains=q)
            | Q(department__department_name__icontains=q)
            | Q(railway_line__line_name__icontains=q)
        )
    city_pk = parse_int_param(city_id)
    division_pk = parse_int_param(division_id)
    department_pk = parse_int_param(department_id)
    category_pk = parse_int_param(category_id)
    line_pk = parse_int_param(line_id)
    has_filters = any([
        q, city_pk, division_pk, department_pk, category_pk, line_pk,
        item_type, status, low_stock == '1', faulty_repair == '1',
        has_available == '1', has_issued == '1',
    ])

    if city_pk:
        qs = qs.filter(division__city_id=city_pk)
    if division_pk:
        qs = qs.filter(division_id=division_pk)
    if department_pk:
        qs = qs.filter(department_id=department_pk)
    if category_pk:
        qs = qs.filter(category_id=category_pk)
    if line_pk:
        qs = qs.filter(railway_line_id=line_pk)
    if item_type:
        qs = qs.filter(item_type=item_type)
    if status:
        qs = qs.filter(inventory_status=status)
    if low_stock == '1':
        qs = InventoryItem.low_stock_queryset(qs)
    if faulty_repair == '1':
        qs = qs.filter(Q(faulty_quantity__gt=0) | Q(under_repair_quantity__gt=0))
    if has_available == '1':
        qs = qs.filter(available_quantity__gt=0)
    if has_issued == '1':
        qs = qs.filter(issued_quantity__gt=0)

    overall_inv = InventoryItem.objects.aggregate(
        total_items=Count('id'),
        total_qty=Coalesce(Sum('total_quantity'), Value(0)),
        avail_qty=Coalesce(Sum('available_quantity'), Value(0)),
        issued_qty=Coalesce(Sum('issued_quantity'), Value(0)),
        faulty_qty=Coalesce(Sum('faulty_quantity'), Value(0)),
        repair_qty=Coalesce(Sum('under_repair_quantity'), Value(0)),
    )
    if has_filters:
        totals = qs.aggregate(
            total_qty=Coalesce(Sum('total_quantity'), Value(0)),
            avail_qty=Coalesce(Sum('available_quantity'), Value(0)),
            issued_qty=Coalesce(Sum('issued_quantity'), Value(0)),
            faulty_qty=Coalesce(Sum('faulty_quantity'), Value(0)),
            repair_qty=Coalesce(Sum('under_repair_quantity'), Value(0)),
        )
    else:
        totals = {
            'total_qty': overall_inv['total_qty'],
            'avail_qty': overall_inv['avail_qty'],
            'issued_qty': overall_inv['issued_qty'],
            'faulty_qty': overall_inv['faulty_qty'],
            'repair_qty': overall_inv['repair_qty'],
        }

    page_size = get_page_size()
    paginator = Paginator(qs.annotate(device_serials_count=Count('device_serials')).order_by(sort), page_size)
    page_obj = paginator.get_page(request.GET.get('page'))
    for obj in page_obj.object_list:
        obj.expected_serial_count = max(obj.initial_stock_quantity, obj.total_quantity) if obj.has_device_serials else 0

    # Category filters (support both ?cat_q= and ?q= when active_tab=='categories')
    cat_q = request.GET.get('cat_q', '').strip()
    if not cat_q and active_tab == 'categories':
        cat_q = request.GET.get('q', '').strip()
    cat_active_filter = request.GET.get('is_active', '').strip()

    cat_qs = ItemCategory.objects.annotate(
        item_count=Count('items', distinct=True),
        total_qty=Coalesce(Sum('items__total_quantity'), Value(0)),
        avail_qty=Coalesce(Sum('items__available_quantity'), Value(0)),
        issued_qty=Coalesce(Sum('items__issued_quantity'), Value(0)),
        faulty_qty=Coalesce(Sum('items__faulty_quantity'), Value(0)),
    ).order_by('name')
    if cat_q:
        cat_qs = cat_qs.filter(Q(name__icontains=cat_q) | Q(code__icontains=cat_q) | Q(description__icontains=cat_q))
    if cat_active_filter in ('1', '0'):
        cat_qs = cat_qs.filter(is_active=(cat_active_filter == '1'))

    cat_paginator = Paginator(cat_qs, page_size)
    cat_page_obj = cat_paginator.get_page(request.GET.get('cat_page'))

    # Quick category filter chips & workspace KPI summary
    category_chips = ItemCategory.objects.filter(is_active=True).annotate(
        item_count=Count('items', distinct=True)
    ).order_by('name')

    low_stock_total = InventoryItem.low_stock_queryset().count()

    workspace_kpis = {
        'total_items': overall_inv['total_items'],
        'total_qty': overall_inv['total_qty'],
        'avail_qty': overall_inv['avail_qty'],
        'issued_qty': overall_inv['issued_qty'],
        'faulty_repair_qty': overall_inv['faulty_qty'] + overall_inv['repair_qty'],
        'low_stock_total': low_stock_total,
        'active_categories': ItemCategory.objects.filter(is_active=True).count(),
        'total_categories': ItemCategory.objects.count(),
    }

    selected_category_obj = ItemCategory.objects.filter(pk=category_pk).first() if category_pk else None
    selected_city_obj = City.objects.filter(pk=city_pk).first() if city_pk else None

    return render(request, 'inventory/item_list.html', {
        'active_tab': active_tab,
        'page_obj': page_obj,
        'totals': totals,
        'categories': cat_page_obj,
        'cat_page_obj': cat_page_obj,
        'category_chips': category_chips,
        'workspace_kpis': workspace_kpis,
        'selected_category_obj': selected_category_obj,
        'selected_city_obj': selected_city_obj,
        'cities': City.objects.filter(is_active=True).order_by('name'),
        'divisions': Division.objects.filter(is_active=True).select_related('city').order_by('division_name'),
        'departments': Department.objects.filter(is_active=True),
        'filter_categories': ItemCategory.objects.filter(is_active=True).order_by('name'),
        'lines': RailwayLine.objects.filter(is_active=True),
        'item_types': InventoryItem.ItemType.choices,
        'status_choices': InventoryItem.Status.choices,
        'cat_q': cat_q,
        'is_active': cat_active_filter,
        'has_advanced_filters': bool(city_id or item_type or status or low_stock == '1'),
        'filters': {
            'q': q,
            'city': city_id,
            'division': division_id,
            'department': department_id,
            'category': category_id,
            'railway_line': line_id,
            'item_type': item_type,
            'status': status,
            'low_stock': low_stock,
            'faulty_repair': faulty_repair,
            'has_available': has_available,
            'has_issued': has_issued,
            'sort': sort,
        },
    })


@viewer_or_admin_required
def item_list(request):
    return _render_inventory_workspace(request, default_tab='items')


@admin_required
def item_create(request):
    next_url = get_safe_next_url(request)
    if request.method == 'POST':
        if not claim_submission_token(request):
            messages.warning(request, 'Duplicate form submission prevented. Please check the Inventory list before retrying.')
            return redirect(next_url or 'inventory:item_list')
        form = InventoryItemCreateForm(request.POST, request.FILES)
        if form.is_valid():
            item = form.save(commit=False)
            initial_qty = form.cleaned_data['initial_quantity']
            try:
                create_inventory_item_with_stock(
                    item,
                    initial_quantity=initial_qty,
                    attachment_files=request.FILES.getlist('attachments'),
                    user=request.user,
                    request=request,
                )
                if item.item_type == InventoryItem.ItemType.SERIALIZED and initial_qty > 1:
                    messages.info(
                        request,
                        f'Inventory item {item.inventory_id} ({item.item_name}) saved. Please enter unique serial numbers for all {initial_qty} devices.',
                    )
                    return redirect('inventory:item_serial_entry', pk=item.pk)
                messages.success(request, f'Inventory item {item.inventory_id} ({item.item_name}) added successfully.')
                return redirect(next_url or reverse('inventory:item_detail', kwargs={'pk': item.pk}))
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        initial = {}
        cat_pk = request.GET.get('category', '').strip()
        div_pk = request.GET.get('division', '').strip()
        dept_pk = request.GET.get('department', '').strip()
        if cat_pk.isdigit():
            initial['category'] = int(cat_pk)
        if div_pk.isdigit():
            initial['division'] = int(div_pk)
        if dept_pk.isdigit():
            initial['department'] = int(dept_pk)
        form = InventoryItemCreateForm(initial=initial)
    return render(request, 'inventory/item_form.html', {
        'form': form,
        'mode': 'Add',
        'next_url': next_url or '',
    })


@admin_required
def item_edit(request, pk):
    item = get_object_or_404(InventoryItem.objects.prefetch_related('attachments', 'device_serials'), pk=pk)
    existing_attachments = list(item.attachments.select_related('uploaded_by').all())
    allocated_qty = (
        item.issued_quantity
        + item.returned_inspection_quantity
        + item.faulty_quantity
        + item.under_repair_quantity
        + item.in_transit_quantity
    )
    if request.method == 'POST':
        form = InventoryItemUpdateForm(request.POST, request.FILES, instance=item)
        remove_att_ids = [
            int(v) for v in request.POST.getlist('remove_attachment_ids') if str(v).isdigit()
        ]
        if form.is_valid():
            try:
                updated, needs_serial_entry = update_inventory_item_with_stock(
                    form,
                    attachment_files=request.FILES.getlist('attachments'),
                    remove_attachment_ids=remove_att_ids,
                    user=request.user,
                    request=request,
                )
                if needs_serial_entry:
                    required_cnt = max(updated.initial_stock_quantity, updated.total_quantity)
                    messages.info(
                        request,
                        f'Inventory item {updated.inventory_id} updated. Please complete device serial numbers for {required_cnt} unit(s).',
                    )
                    return redirect('inventory:item_serial_entry', pk=updated.pk)
                messages.success(request, f'Inventory item {updated.inventory_id} updated.')
                return redirect('inventory:item_detail', pk=updated.pk)
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        form = InventoryItemUpdateForm(instance=item)
    return render(request, 'inventory/item_form.html', {
        'form': form,
        'mode': 'Edit',
        'item': item,
        'existing_attachments': existing_attachments,
        'allocated_qty': allocated_qty,
    })


@admin_required
@require_POST
def item_delete(request, pk):
    item = get_object_or_404(InventoryItem, pk=pk)
    inv_id = item.inventory_id
    next_url = get_safe_next_url(request)
    try:
        delete_inventory_item(pk, user=request.user, request=request)
        messages.success(request, f'Inventory item {inv_id} deleted.')
        return redirect(next_url or 'inventory:item_list')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        if next_url:
            return redirect(next_url)
        return redirect('inventory:item_detail', pk=pk)


@viewer_or_admin_required
def item_detail(request, pk):
    item = get_object_or_404(
        InventoryItem.objects.select_related(
            'category',
            'division',
            'division__city',
            'department',
            'railway_line',
            'storage_location',
            'created_by',
            'warranty_invoice_uploaded_by',
        ),
        pk=pk,
    )
    device_serials = item.device_serials.select_related('assigned_issue', 'active_return').all()
    attachments = item.attachments.select_related('uploaded_by').all()
    expected_serial_count = item.expected_device_serial_count
    ledger_entries = item.ledger_entries.select_related('division', 'performed_by')[:40]
    outgoing_list = item.outgoing_issues.select_related('division', 'department')[:20]
    inward_list = item.inward_receipts.select_related('receiving_division', 'department')[:20]
    return_list = item.return_records.select_related('division', 'department')[:20]
    transfer_list = item.outgoing_transfers.select_related('sending_division', 'receiving_division')[:20]

    return render(request, 'inventory/item_detail.html', {
        'item': item,
        'device_serials': device_serials,
        'attachments': attachments,
        'expected_serial_count': expected_serial_count,
        'warranty_form': WarrantyInvoiceForm(),
        'ledger_entries': ledger_entries,
        'outgoing_list': outgoing_list,
        'inward_list': inward_list,
        'return_list': return_list,
        'transfer_list': transfer_list,
        'adjustment_form': StockAdjustmentForm(),
    })


@admin_required
def item_serial_entry(request, pk):
    item = get_object_or_404(
        InventoryItem.objects.select_related('category', 'division', 'department'),
        pk=pk,
    )
    required_count = max(item.total_quantity + item.scrapped_quantity, item.device_serials.count())
    if required_count < 1 or (not item.has_device_serials and required_count <= 1):
        messages.info(request, f'Item {item.inventory_id} has quantity {required_count}; individual serial entry applies when quantity is greater than 1.')
        return redirect('inventory:item_detail', pk=item.pk)

    if request.method == 'POST':
        form = DeviceSerialEntryForm(request.POST, count=required_count, item=item)
        if form.is_valid():
            try:
                master_sn = form.cleaned_data.get('master_serial_number') if 'master_serial_number' in request.POST else None
                has_device_fields = any(f'device_serial_{idx}' in request.POST for idx in range(1, required_count + 1))
                device_sns = form.get_ordered_device_serials() if has_device_fields else None
                save_device_serial_numbers(
                    item.pk,
                    form.get_ordered_serials(),
                    device_serial_numbers=device_sns,
                    master_serial_number=master_sn,
                    user=request.user,
                    request=request,
                )
                messages.success(
                    request,
                    f'Saved {required_count} unique device serial number(s) for {item.inventory_id} ({item.item_name}).',
                )
                return redirect('inventory:item_list')
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        form = DeviceSerialEntryForm(count=required_count, item=item)

    serial_rows = [
        {
            'index': idx,
            'device_field': form[f'device_serial_{idx}'],
            'serial_field': form[f'serial_{idx}'],
        }
        for idx in range(1, required_count + 1)
    ]
    serial_fields = [row['serial_field'] for row in serial_rows]
    return render(request, 'inventory/item_serial_entry.html', {
        'item': item,
        'form': form,
        'serial_rows': serial_rows,
        'serial_fields': serial_fields,
        'required_count': required_count,
    })


@admin_required
@require_POST
def warranty_invoice_manage(request, pk):
    item = get_object_or_404(InventoryItem, pk=pk)
    action = request.POST.get('action', 'upload').strip().lower()
    if action == 'delete':
        if item.warranty_invoice_document:
            old_name = item.warranty_invoice_document.name
            item.warranty_invoice_document.delete(save=False)
            item.warranty_invoice_document = None
            item.warranty_invoice_uploaded_by = None
            item.warranty_invoice_uploaded_at = None
            item.save(update_fields=[
                'warranty_invoice_document',
                'warranty_invoice_uploaded_by',
                'warranty_invoice_uploaded_at',
                'updated_at',
            ])
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Warranty Invoice',
                inventory_id=item.inventory_id,
                transaction_id=item.inventory_id,
                previous_value={'warranty_invoice_document': old_name},
                updated_value={'warranty_invoice_document': None},
                remarks=f'Admin removed warranty invoice from {item.inventory_id}',
                request=request,
            )
            messages.success(request, f'Warranty Invoice removed from {item.inventory_id}.')
        else:
            messages.info(request, 'No Warranty Invoice is attached to remove.')
        return redirect('inventory:item_detail', pk=item.pk)

    form = WarrantyInvoiceForm(request.POST, request.FILES, instance=item)
    if form.is_valid():
        updated = form.save(commit=False)
        updated.warranty_invoice_uploaded_by = request.user
        updated.warranty_invoice_uploaded_at = timezone.now()
        updated.save()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.UPDATE,
            module='Warranty Invoice',
            inventory_id=updated.inventory_id,
            transaction_id=updated.inventory_id,
            updated_value={'warranty_invoice_document': updated.warranty_invoice_document.name},
            remarks=f'Uploaded/updated warranty invoice for {updated.inventory_id}',
            request=request,
        )
        messages.success(request, f'Warranty Invoice saved for {updated.inventory_id}.')
    else:
        errs = '; '.join(msg for field_errs in form.errors.values() for msg in field_errs)
        messages.error(request, errs or 'Unable to upload Warranty Invoice.')
    return redirect('inventory:item_detail', pk=item.pk)


@admin_required
@require_POST
def attachment_add(request, pk):
    """Admin-only endpoint to attach one or more files directly from the Inventory Details page."""
    item = get_object_or_404(InventoryItem, pk=pk)
    files = request.FILES.getlist('attachments')
    if not files:
        messages.error(request, 'Please select at least one attachment file to upload.')
        return redirect('inventory:item_detail', pk=item.pk)
    try:
        for f in files:
            validate_document_file(
                f,
                label=f'Attachment "{getattr(f, "name", "file")}"',
                allowed_exts=ALLOWED_ATTACHMENT_EXTENSIONS,
            )
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        return redirect('inventory:item_detail', pk=item.pk)

    with transaction.atomic():
        saved_names = []
        for f in files:
            att = InventoryAttachment.objects.create(
                inventory_item=item,
                file=f,
                title=getattr(f, 'name', '')[:255],
                uploaded_by=request.user,
            )
            saved_names.append(att.file_name)
        log_activity(
            user=request.user,
            action=ActivityLog.Action.UPDATE,
            module='Inventory Attachments',
            inventory_id=item.inventory_id,
            transaction_id=item.inventory_id,
            updated_value={'attachments_added': saved_names},
            remarks=f'Uploaded {len(saved_names)} attachment(s) to {item.inventory_id}',
            request=request,
        )
    messages.success(request, f'Uploaded {len(saved_names)} attachment(s) to {item.inventory_id}.')
    return redirect('inventory:item_detail', pk=item.pk)


@admin_required
@require_POST
def attachment_delete(request, pk, att_pk):
    """Admin-only endpoint to delete a specific attachment on an InventoryItem."""
    item = get_object_or_404(InventoryItem, pk=pk)
    att = get_object_or_404(InventoryAttachment, pk=att_pk, inventory_item=item)
    fname = att.file_name
    with transaction.atomic():
        if att.file:
            att.file.delete(save=False)
        att.delete()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CANCEL,
            module='Inventory Attachments',
            inventory_id=item.inventory_id,
            transaction_id=item.inventory_id,
            previous_value={'deleted_attachment': fname},
            remarks=f'Removed attachment {fname} from {item.inventory_id}',
            request=request,
        )
    messages.success(request, f'Attachment "{fname}" removed from {item.inventory_id}.')
    return redirect('inventory:item_detail', pk=item.pk)


@admin_required
def item_adjust_stock(request, pk):
    if request.method != 'POST':
        return redirect('inventory:item_detail', pk=pk)

    if not claim_submission_token(request):
        messages.warning(request, 'Duplicate stock adjustment submission ignored.')
        return redirect('inventory:item_detail', pk=pk)

    form = StockAdjustmentForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Invalid stock adjustment inputs.')
        return redirect('inventory:item_detail', pk=pk)

    adj_type = form.cleaned_data['adjustment_type']
    qty = form.cleaned_data['quantity']
    remarks = form.cleaned_data['remarks']

    try:
        with transaction.atomic():
            item = InventoryItem.objects.select_for_update().get(pk=pk)
            if item.item_type == InventoryItem.ItemType.SERIALIZED:
                raise ValidationError('Stock adjustments are only supported for Consumable items; use Inward/Returns for serialized units.')
            before = _snapshot_buckets(item)
            if adj_type == 'ADD':
                item.available_quantity += qty
                delta = qty
            else:
                if qty > item.available_quantity:
                    raise ValidationError(f'Cannot deduct {qty}; only {item.available_quantity} available.')
                item.available_quantity -= qty
                delta = -qty
            item.save()

            _create_ledger_entry(
                item=item,
                before=before,
                transaction_type=StockLedger.TransactionType.ADJUSTMENT,
                reference_id=item.inventory_id,
                quantity_changed=delta,
                division=item.division,
                user=request.user,
                remarks=remarks,
            )
            log_activity(
                user=request.user,
                action=ActivityLog.Action.ADJUST,
                module='Inventory Master',
                inventory_id=item.inventory_id,
                transaction_id=item.inventory_id,
                previous_value={'available': before['available']},
                updated_value={'available': item.available_quantity},
                remarks=f'Stock adjustment ({delta:+d}): {remarks}',
                request=request,
            )
        invalidate_dashboard_cache()
        messages.success(request, f'Stock adjusted for {item.inventory_id}.')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('inventory:item_detail', pk=pk)


@viewer_or_admin_required
def item_info_api(request):
    item_id = request.GET.get('item_id', '').strip()
    if not item_id or not item_id.isdigit():
        return JsonResponse({'error': 'Invalid item_id'}, status=400)
    item = (
        InventoryItem.objects.select_related(
            'category', 'division', 'division__city', 'department', 'railway_line', 'storage_location'
        )
        .filter(pk=int(item_id))
        .first()
    )
    if not item:
        return JsonResponse({'error': 'Item not found'}, status=404)
    avail_serials = list(
        item.device_serials.filter(
            status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
            active_transfer__isnull=True,
        )
        .order_by('unit_index', 'id')
        .values('id', 'unit_index', 'serial_number', 'device_serial_number', 'status')
    )
    return JsonResponse({
        'id': item.pk,
        'inventory_id': item.inventory_id,
        'item_name': item.item_name,
        'item_type': item.item_type,
        'item_type_label': item.get_item_type_display(),
        'has_device_serials': item.has_device_serials,
        'device_serials_count': item.device_serials.count(),
        'available_device_serials': avail_serials,
        'serial_number': item.serial_number or '',
        'device_serial_number': item.device_serial_number or '',
        'master_serial_number': item.master_serial_number or '',
        'part_number': item.part_number or '',
        'unit': item.unit_of_measurement,
        'total_quantity': item.total_quantity,
        'available_quantity': item.available_quantity,
        'issued_quantity': item.issued_quantity,
        'faulty_quantity': item.faulty_quantity,
        'status': item.inventory_status,
        'status_label': item.get_inventory_status_display(),
        'category_id': item.category_id,
        'category_label': str(item.category),
        'division_id': item.division_id,
        'division_label': str(item.division),
        'department_id': item.department_id,
        'department_label': str(item.department),
        'railway_line_id': item.railway_line_id or '',
        'storage_location_id': item.storage_location_id or '',
        'storage_name': item.storage_location.name if item.storage_location else item.station_location,
        'station_location': item.station_location or (item.storage_location.name if item.storage_location else ''),
    })


@viewer_or_admin_required
def item_search_api(request):
    """Lightweight paginated JSON search across 1-10 lakh InventoryItem rows for transaction forms."""
    q = request.GET.get('q', '').strip()
    available_only = request.GET.get('available_only', '').strip() == '1'
    qs = InventoryItem.objects.select_related('division', 'department').order_by('inventory_id')
    if available_only:
        qs = qs.filter(available_quantity__gt=0).exclude(inventory_status=InventoryItem.Status.SCRAPPED)
    if q:
        qs = qs.filter(
            Q(inventory_id__icontains=q)
            | Q(item_name__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(device_serial_number__icontains=q)
            | Q(master_serial_number__icontains=q)
            | Exists(
                InventoryDeviceSerial.objects.filter(
                    Q(serial_number__icontains=q) | Q(device_serial_number__icontains=q),
                    inventory_item=OuterRef('pk'),
                )
            )
            | Q(part_number__icontains=q)
        )
    rows = [
        {
            'id': item.pk,
            'label': str(item),
            'inventory_id': item.inventory_id,
            'available_quantity': item.available_quantity,
            'division_code': item.division.division_code,
        }
        for item in qs[:40]
    ]
    return JsonResponse({'results': rows})


@viewer_or_admin_required
def category_list(request):
    return _render_inventory_workspace(request, default_tab='categories')


@viewer_or_admin_required
def category_detail(request, pk):
    cat = get_object_or_404(
        ItemCategory.objects.annotate(
            item_count=Count('items', distinct=True),
            total_qty=Coalesce(Sum('items__total_quantity'), Value(0)),
            avail_qty=Coalesce(Sum('items__available_quantity'), Value(0)),
            issued_qty=Coalesce(Sum('items__issued_quantity'), Value(0)),
            faulty_qty=Coalesce(Sum('items__faulty_quantity'), Value(0)),
        ),
        pk=pk,
    )
    q = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    items_qs = InventoryItem.objects.filter(category=cat).select_related(
        'division', 'department', 'railway_line', 'storage_location'
    )
    if q:
        items_qs = items_qs.filter(
            Q(inventory_id__icontains=q)
            | Q(item_name__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(device_serial_number__icontains=q)
            | Q(master_serial_number__icontains=q)
        )
    if status:
        items_qs = items_qs.filter(inventory_status=status)

    paginator = Paginator(items_qs.order_by('inventory_id'), get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'inventory/category_detail.html', {
        'category': cat,
        'page_obj': page_obj,
        'q': q,
        'status': status,
        'status_choices': InventoryItem.Status.choices,
    })


@admin_required
def category_create(request):
    next_url = get_safe_next_url(request)
    if request.method == 'POST':
        form = ItemCategoryForm(request.POST)
        if form.is_valid():
            cat = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.CREATE,
                module='Item Categories',
                transaction_id=cat.code,
                updated_value={'name': cat.name, 'code': cat.code},
                remarks=f'Created category {cat}',
                request=request,
            )
            messages.success(request, f'Category "{cat.name}" created.')
            return redirect(next_url or f"{reverse('inventory:item_list')}?tab=categories")
    else:
        form = ItemCategoryForm()
    return render(request, 'inventory/category_form.html', {
        'form': form,
        'mode': 'Create',
        'next_url': next_url or '',
    })


@admin_required
@require_POST
def category_quick_create(request):
    form = ItemCategoryForm(request.POST)
    if form.is_valid():
        cat = form.save()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CREATE,
            module='Item Categories',
            transaction_id=cat.code,
            updated_value={'name': cat.name, 'code': cat.code},
            remarks=f'Quick-created category {cat}',
            request=request,
        )
        return JsonResponse({
            'id': cat.pk,
            'name': cat.name,
            'code': cat.code,
            'label': str(cat),
        }, status=201)
    return JsonResponse({'errors': form.errors}, status=400)


@admin_required
def category_edit(request, pk):
    cat = get_object_or_404(ItemCategory, pk=pk)
    if request.method == 'POST':
        old = {'name': cat.name, 'code': cat.code, 'is_active': cat.is_active}
        form = ItemCategoryForm(request.POST, instance=cat)
        if form.is_valid():
            cat = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Item Categories',
                transaction_id=cat.code,
                previous_value=old,
                updated_value={'name': cat.name, 'code': cat.code, 'is_active': cat.is_active},
                remarks=f'Updated category {cat}',
                request=request,
            )
            messages.success(request, f'Category "{cat.name}" updated.')
            return redirect(f"{reverse('inventory:item_list')}?tab=categories")
    else:
        form = ItemCategoryForm(instance=cat)
    return render(request, 'inventory/category_form.html', {'form': form, 'mode': 'Edit', 'category': cat})


@admin_required
@require_POST
def category_delete(request, pk):
    cat = get_object_or_404(ItemCategory, pk=pk)
    cat_name = str(cat)
    cat_code = cat.code
    next_url = get_safe_next_url(request)
    try:
        cat.delete()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CANCEL,
            module='Item Categories',
            transaction_id=cat_code,
            previous_value={'name': cat_name},
            remarks=f'Deleted unused category {cat_name}',
            request=request,
        )
        messages.success(request, f'Category "{cat_name}" deleted.')
        return redirect(next_url or f"{reverse('inventory:item_list')}?tab=categories")
    except ProtectedError:
        messages.error(
            request,
            f'Cannot delete category "{cat_name}" because inventory or inward records are linked to it. Edit it to Inactive instead.',
        )
        if next_url:
            return redirect(next_url)
        return redirect('inventory:category_detail', pk=pk)


@viewer_or_admin_required
def ledger_list(request):
    q = request.GET.get('q', '').strip()
    tx_type = request.GET.get('transaction_type', '').strip()
    qs = StockLedger.objects.select_related('inventory_item', 'division', 'performed_by').all()
    if q:
        qs = qs.filter(
            Q(ledger_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(reference_id__icontains=q)
        )
    if tx_type:
        qs = qs.filter(transaction_type=tx_type)

    paginator = Paginator(qs, get_page_size(30))
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'inventory/ledger_list.html', {
        'page_obj': page_obj,
        'q': q,
        'tx_type': tx_type,
        'tx_types': StockLedger.TransactionType.choices,
    })


@admin_required
@require_POST
def ledger_delete(request, pk):
    raise PermissionDenied('Immutable stock ledger records cannot be deleted.')
