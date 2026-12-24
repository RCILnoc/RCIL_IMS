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
from inventory.models import InventoryItem
from inventory.utils import get_page_size, get_safe_next_url, parse_int_param
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from returns.models import ReturnedFaultyItem
from .forms import RailwayLineForm, StorageLocationForm
from .models import RailwayLine, StorageLocation


def _annotate_line_metrics(queryset):
    return queryset.annotate(
        assigned_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
        available_qty=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
        issued_qty=Coalesce(Sum('inventory_items__issued_quantity'), Value(0)),
        faulty_qty=Coalesce(Sum('inventory_items__faulty_quantity'), Value(0)),
        returned_qty=Coalesce(Sum('inventory_items__returned_inspection_quantity'), Value(0)),
        item_count=Count('inventory_items', distinct=True),
    )


@viewer_or_admin_required
def line_list(request):
    q = request.GET.get('q', '').strip()
    division_id = request.GET.get('division', '').strip()
    qs = _annotate_line_metrics(RailwayLine.objects.select_related('division', 'department').all())

    if q:
        qs = qs.filter(
            Q(line_name__icontains=q)
            | Q(line_code__icontains=q)
            | Q(station_location__icontains=q)
            | Q(inventory_purpose__icontains=q)
        )
    div_pk = parse_int_param(division_id)
    if div_pk:
        qs = qs.filter(division_id=div_pk)

    qs = qs.order_by('division__division_name', 'line_name', 'id')
    paginator = Paginator(qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    lines = list(page_obj.object_list)
    line_ids = [ln.id for ln in lines]

    if line_ids:
        issued_to_line_map = dict(
            OutgoingIssue.objects.filter(railway_line_id__in=line_ids)
            .exclude(status=OutgoingIssue.Status.CANCELLED)
            .values('railway_line_id')
            .annotate(q=Coalesce(Sum('quantity_issued'), Value(0)))
            .values_list('railway_line_id', 'q')
        )
        inward_line_map = dict(
            InwardReceipt.objects.filter(
                railway_line_id__in=line_ids,
                inspection_status__in=[
                    InwardReceipt.InspectionStatus.APPROVED,
                    InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
                ],
            )
            .values('railway_line_id')
            .annotate(q=Coalesce(Sum('accepted_quantity'), Value(0)))
            .values_list('railway_line_id', 'q')
        )
        returned_line_map = dict(
            ReturnedFaultyItem.objects.filter(railway_line_id__in=line_ids)
            .values('railway_line_id')
            .annotate(q=Coalesce(Sum('returned_quantity'), Value(0)))
            .values_list('railway_line_id', 'q')
        )
    else:
        issued_to_line_map = {}
        inward_line_map = {}
        returned_line_map = {}

    for line in lines:
        line.section_issued_total = issued_to_line_map.get(line.id, 0)
        line.section_received_total = inward_line_map.get(line.id, 0)
        line.section_returned_total = returned_line_map.get(line.id, 0)

    return render(request, 'railway_lines/line_list.html', {
        'lines': page_obj,
        'page_obj': page_obj,
        'divisions': Division.objects.filter(is_active=True),
        'q': q,
        'division_id': division_id,
        'line_total_count': RailwayLine.objects.count(),
        'storage_total_count': StorageLocation.objects.count(),
    })


@admin_required
def line_create(request):
    if request.method == 'POST':
        form = RailwayLineForm(request.POST)
        if form.is_valid():
            line = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.CREATE,
                module='Railway Lines',
                transaction_id=line.line_code,
                updated_value={'line_name': line.line_name, 'division': line.division.division_code},
                remarks=f'Created railway line/section {line}',
                request=request,
            )
            messages.success(request, f'Railway Line "{line.line_name}" created.')
            return redirect('railway_lines:line_list')
    else:
        form = RailwayLineForm()
    return render(request, 'railway_lines/line_form.html', {'form': form, 'mode': 'Create'})


@admin_required
def line_edit(request, pk):
    line = get_object_or_404(RailwayLine, pk=pk)
    if request.method == 'POST':
        old = {'line_name': line.line_name, 'station_location': line.station_location}
        form = RailwayLineForm(request.POST, instance=line)
        if form.is_valid():
            line = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Railway Lines',
                transaction_id=line.line_code,
                previous_value=old,
                updated_value={'line_name': line.line_name, 'station_location': line.station_location},
                remarks=f'Updated railway line/section {line}',
                request=request,
            )
            messages.success(request, f'Railway Line "{line.line_name}" updated.')
            return redirect('railway_lines:line_detail', pk=line.pk)
    else:
        form = RailwayLineForm(instance=line)
    return render(request, 'railway_lines/line_form.html', {'form': form, 'mode': 'Edit', 'line': line})


@admin_required
@require_POST
def line_delete(request, pk):
    line = get_object_or_404(RailwayLine, pk=pk)
    line_name = line.line_name
    line_code = line.line_code
    next_url = get_safe_next_url(request)
    try:
        line.delete()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CANCEL,
            module='Railway Lines',
            transaction_id=line_code,
            previous_value={'line_name': line_name, 'line_code': line_code},
            remarks=f'Deleted railway line/section {line_name} ({line_code})',
            request=request,
        )
        messages.success(request, f'Railway Line "{line_name}" deleted.')
        return redirect(next_url or 'railway_lines:line_list')
    except ProtectedError:
        messages.error(request, f'Cannot delete railway line "{line_name}" because linked records protect it.')
        if next_url:
            return redirect(next_url)
        return redirect('railway_lines:line_detail', pk=pk)


@viewer_or_admin_required
def line_detail(request, pk):
    line = get_object_or_404(
        _annotate_line_metrics(RailwayLine.objects.select_related('division', 'department')),
        pk=pk,
    )
    assigned_items = InventoryItem.objects.filter(railway_line=line).select_related('category', 'department', 'storage_location')
    issued_records = OutgoingIssue.objects.filter(railway_line=line).select_related('inventory_item', 'department')[:25]
    return_records = ReturnedFaultyItem.objects.filter(railway_line=line).select_related('inventory_item', 'department')[:25]
    inward_records = InwardReceipt.objects.filter(railway_line=line).select_related('inventory_item', 'department')[:25]

    paginator = Paginator(assigned_items.order_by('inventory_id'), 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'railway_lines/line_detail.html', {
        'line': line,
        'page_obj': page_obj,
        'issued_records': issued_records,
        'return_records': return_records,
        'inward_records': inward_records,
    })


@viewer_or_admin_required
def line_compare(request):
    all_lines = RailwayLine.objects.select_related('division').filter(is_active=True)
    selected_ids = request.GET.getlist('lines')
    if not selected_ids:
        selected_ids = list(all_lines.values_list('id', flat=True)[:4])
    else:
        selected_ids = [int(i) for i in selected_ids if i.isdigit()]

    compared_lines = list(_annotate_line_metrics(RailwayLine.objects.filter(id__in=selected_ids).select_related('division', 'department')))
    cmp_ids = [ln.id for ln in compared_lines]
    if cmp_ids:
        cmp_issued_map = dict(
            OutgoingIssue.objects.filter(railway_line_id__in=cmp_ids)
            .exclude(status=OutgoingIssue.Status.CANCELLED)
            .values('railway_line_id')
            .annotate(q=Coalesce(Sum('quantity_issued'), Value(0)))
            .values_list('railway_line_id', 'q')
        )
        cmp_inward_map = dict(
            InwardReceipt.objects.filter(
                railway_line_id__in=cmp_ids,
                inspection_status__in=[
                    InwardReceipt.InspectionStatus.APPROVED,
                    InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
                ],
            )
            .values('railway_line_id')
            .annotate(q=Coalesce(Sum('accepted_quantity'), Value(0)))
            .values_list('railway_line_id', 'q')
        )
        cmp_returned_map = dict(
            ReturnedFaultyItem.objects.filter(railway_line_id__in=cmp_ids)
            .values('railway_line_id')
            .annotate(q=Coalesce(Sum('returned_quantity'), Value(0)))
            .values_list('railway_line_id', 'q')
        )
    else:
        cmp_issued_map, cmp_inward_map, cmp_returned_map = {}, {}, {}

    for ln in compared_lines:
        ln.section_issued_total = cmp_issued_map.get(ln.id, 0)
        ln.section_received_total = cmp_inward_map.get(ln.id, 0)
        ln.section_faulty_returns = cmp_returned_map.get(ln.id, 0)

    chart_data = {
        'labels': [ln.line_code for ln in compared_lines],
        'available': [ln.available_qty for ln in compared_lines],
        'issued': [ln.section_issued_total for ln in compared_lines],
        'faulty': [ln.faulty_qty + ln.section_faulty_returns for ln in compared_lines],
        'received': [ln.section_received_total for ln in compared_lines],
    }

    return render(request, 'railway_lines/line_compare.html', {
        'all_lines': all_lines,
        'selected_ids': selected_ids,
        'compared_lines': compared_lines,
        'chart_data': chart_data,
    })


@viewer_or_admin_required
def storage_list(request):
    division_id = request.GET.get('division', '').strip()
    qs = StorageLocation.objects.select_related('division', 'department', 'railway_line').annotate(
        item_count=Count('inventory_items', distinct=True),
        total_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
    )
    div_pk = parse_int_param(division_id)
    if div_pk:
        qs = qs.filter(division_id=div_pk)
    qs = qs.order_by('division__division_name', 'name', 'id')
    paginator = Paginator(qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'railway_lines/storage_list.html', {
        'locations': page_obj,
        'page_obj': page_obj,
        'divisions': Division.objects.filter(is_active=True),
        'division_id': division_id,
        'line_total_count': RailwayLine.objects.count(),
        'storage_total_count': StorageLocation.objects.count(),
    })


@admin_required
def storage_create(request):
    if request.method == 'POST':
        form = StorageLocationForm(request.POST)
        if form.is_valid():
            loc = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.CREATE,
                module='Storage Locations',
                transaction_id=loc.code,
                updated_value={'name': loc.name, 'division': loc.division.division_code},
                remarks=f'Created storage location {loc}',
                request=request,
            )
            messages.success(request, f'Storage Location "{loc.name}" created.')
            return redirect('railway_lines:storage_list')
    else:
        form = StorageLocationForm()
    return render(request, 'railway_lines/storage_form.html', {'form': form, 'mode': 'Create'})


@viewer_or_admin_required
def storage_detail(request, pk):
    loc = get_object_or_404(
        StorageLocation.objects.select_related('division', 'department', 'railway_line').annotate(
            item_count=Count('inventory_items', distinct=True),
            total_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
            available_qty=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
        ),
        pk=pk,
    )
    items_qs = InventoryItem.objects.filter(storage_location=loc).select_related(
        'category', 'department', 'railway_line'
    ).order_by('inventory_id')
    paginator = Paginator(items_qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'railway_lines/storage_detail.html', {
        'loc': loc,
        'page_obj': page_obj,
    })


@admin_required
def storage_edit(request, pk):
    loc = get_object_or_404(StorageLocation, pk=pk)
    if request.method == 'POST':
        form = StorageLocationForm(request.POST, instance=loc)
        if form.is_valid():
            loc = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Storage Locations',
                transaction_id=loc.code,
                updated_value={'name': loc.name, 'division': loc.division.division_code},
                remarks=f'Updated storage location {loc}',
                request=request,
            )
            messages.success(request, f'Storage Location "{loc.name}" updated.')
            return redirect('railway_lines:storage_list')
    else:
        form = StorageLocationForm(instance=loc)
    return render(request, 'railway_lines/storage_form.html', {'form': form, 'mode': 'Edit', 'location': loc})


@admin_required
@require_POST
def storage_delete(request, pk):
    loc = get_object_or_404(StorageLocation, pk=pk)
    loc_name = loc.name
    loc_code = loc.code
    next_url = get_safe_next_url(request)
    try:
        loc.delete()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CANCEL,
            module='Storage Locations',
            transaction_id=loc_code,
            previous_value={'name': loc_name, 'code': loc_code},
            remarks=f'Deleted storage location {loc_name} ({loc_code})',
            request=request,
        )
        messages.success(request, f'Storage Location "{loc_name}" deleted.')
    except ProtectedError:
        messages.error(request, f'Cannot delete storage location "{loc_name}" because linked records protect it.')
    return redirect(next_url or 'railway_lines:storage_list')
