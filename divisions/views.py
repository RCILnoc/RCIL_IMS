from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, F, IntegerField, OuterRef, ProtectedError, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required, viewer_or_admin_required
from audit.models import ActivityLog
from audit.services import log_activity
from departments.models import Department
from inventory.models import InventoryItem, ItemCategory
from inventory.utils import date_range_bounds, get_page_size, get_safe_next_url, invalidate_dashboard_cache, parse_int_param
from inward.models import InwardReceipt
from railway_lines.models import RailwayLine, StorageLocation
from .forms import CityForm, DivisionForm
from .models import City, Division


def _div_inv_subquery(expr):
    return Coalesce(
        Subquery(
            InventoryItem.objects.filter(division_id=OuterRef('pk'))
            .values('division_id')
            .annotate(val=expr)
            .values('val')[:1],
            output_field=IntegerField(),
        ),
        Value(0),
    )


def _annotate_division_metrics(queryset):
    """Annotate division stock & structure counts without multi-join Cartesian inflation."""
    return queryset.annotate(
        total_qty=_div_inv_subquery(Sum('total_quantity')),
        available_qty=_div_inv_subquery(Sum('available_quantity')),
        issued_qty=_div_inv_subquery(Sum('issued_quantity')),
        returned_qty=_div_inv_subquery(Sum('returned_inspection_quantity')),
        faulty_qty=_div_inv_subquery(Sum('faulty_quantity')),
        under_repair_qty=_div_inv_subquery(Sum('under_repair_quantity')),
        in_transit_qty=_div_inv_subquery(Sum('in_transit_quantity')),
        low_stock_count=Coalesce(
            Subquery(
                InventoryItem.objects.filter(
                    division_id=OuterRef('pk'),
                    pk__in=InventoryItem.low_stock_queryset().values('pk'),
                )
                .values('division_id')
                .annotate(cnt=Count('id'))
                .values('cnt')[:1],
                output_field=IntegerField(),
            ),
            Value(0),
        ),
        item_count=_div_inv_subquery(Count('id')),
        department_count=Coalesce(
            Subquery(
                Department.objects.filter(division_id=OuterRef('pk'))
                .values('division_id')
                .annotate(cnt=Count('id'))
                .values('cnt')[:1],
                output_field=IntegerField(),
            ),
            Value(0),
        ),
        line_count=Coalesce(
            Subquery(
                RailwayLine.objects.filter(division_id=OuterRef('pk'))
                .values('division_id')
                .annotate(cnt=Count('id'))
                .values('cnt')[:1],
                output_field=IntegerField(),
            ),
            Value(0),
        ),
    )


def _render_divisions_and_cities(request, default_tab='divisions'):
    active_tab = request.GET.get('tab', default_tab).strip()
    if active_tab not in ('divisions', 'cities'):
        active_tab = default_tab

    # Division filters
    q = request.GET.get('q', '').strip() if active_tab == 'divisions' else request.GET.get('div_q', '').strip()
    zone = request.GET.get('zone', '').strip()
    city_id = request.GET.get('city', '').strip()
    div_active = request.GET.get('div_active', '').strip()

    div_qs = _annotate_division_metrics(Division.objects.select_related('city').all()).order_by('division_name', 'id')
    if q:
        div_qs = div_qs.filter(
            Q(division_name__icontains=q)
            | Q(division_code__icontains=q)
            | Q(location__icontains=q)
            | Q(in_charge__icontains=q)
            | Q(city__name__icontains=q)
            | Q(railway_zone__icontains=q)
        )
    if zone:
        div_qs = div_qs.filter(railway_zone__icontains=zone)
    city_pk = parse_int_param(city_id)
    if city_pk:
        div_qs = div_qs.filter(city_id=city_pk)
    if div_active in ('1', '0'):
        div_qs = div_qs.filter(is_active=(div_active == '1'))

    page_size = get_page_size()
    div_paginator = Paginator(div_qs, page_size)
    div_page_obj = div_paginator.get_page(request.GET.get('page'))

    div_ids = [d.id for d in div_page_obj.object_list]
    received_map = (
        dict(
            InwardReceipt.objects.filter(
                receiving_division_id__in=div_ids,
                inspection_status__in=[
                    InwardReceipt.InspectionStatus.APPROVED,
                    InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
                ],
            )
            .values('receiving_division_id')
            .annotate(total_rec=Coalesce(Sum('accepted_quantity'), Value(0)))
            .values_list('receiving_division_id', 'total_rec')
        )
        if div_ids
        else {}
    )

    for div in div_page_obj.object_list:
        div.received_qty = received_map.get(div.id, 0)

    # City filters (support both ?city_q= and legacy ?q= when on cities tab)
    city_q = request.GET.get('city_q', '').strip()
    if not city_q and active_tab == 'cities':
        city_q = request.GET.get('q', '').strip()
    state = request.GET.get('state', '').strip()
    city_active = request.GET.get('city_active', '').strip()

    cities_qs = City.objects.annotate(
        division_count=Count('divisions', distinct=True),
        total_qty=Coalesce(Sum('divisions__inventory_items__total_quantity'), Value(0)),
        avail_qty=Coalesce(Sum('divisions__inventory_items__available_quantity'), Value(0)),
        issued_qty=Coalesce(Sum('divisions__inventory_items__issued_quantity'), Value(0)),
        faulty_qty=Coalesce(Sum('divisions__inventory_items__faulty_quantity'), Value(0)),
    ).order_by('name')

    if city_q:
        cities_qs = cities_qs.filter(
            Q(name__icontains=city_q) | Q(code__icontains=city_q) | Q(state__icontains=city_q)
        )
    if state:
        cities_qs = cities_qs.filter(state__icontains=state)
    if city_active in ('1', '0'):
        cities_qs = cities_qs.filter(is_active=(city_active == '1'))

    city_paginator = Paginator(cities_qs, page_size)
    city_page_obj = city_paginator.get_page(request.GET.get('city_page'))

    # Workspace KPI summary (unfiltered network totals)
    inv_totals = InventoryItem.objects.aggregate(
        total_qty=Coalesce(Sum('total_quantity'), Value(0)),
        avail_qty=Coalesce(Sum('available_quantity'), Value(0)),
        issued_qty=Coalesce(Sum('issued_quantity'), Value(0)),
        faulty_qty=Coalesce(Sum('faulty_quantity'), Value(0)),
        repair_qty=Coalesce(Sum('under_repair_quantity'), Value(0)),
    )
    low_stock_total = InventoryItem.low_stock_queryset().count()

    kpis = {
        'total_divisions': Division.objects.count(),
        'active_divisions': Division.objects.filter(is_active=True).count(),
        'total_cities': City.objects.count(),
        'active_cities': City.objects.filter(is_active=True).count(),
        'total_qty': inv_totals['total_qty'],
        'avail_qty': inv_totals['avail_qty'],
        'issued_qty': inv_totals['issued_qty'],
        'faulty_repair_qty': inv_totals['faulty_qty'] + inv_totals['repair_qty'],
        'low_stock_total': low_stock_total,
    }

    zones = Division.objects.exclude(railway_zone='').values_list('railway_zone', flat=True).distinct().order_by('railway_zone')
    city_filter_options = City.objects.annotate(
        div_count=Count('divisions', distinct=True)
    ).filter(is_active=True).order_by('name')
    states = City.objects.exclude(state='').values_list('state', flat=True).distinct().order_by('state')

    selected_city_obj = City.objects.filter(pk=city_pk).first() if city_pk else None

    return render(request, 'divisions/division_list.html', {
        'active_tab': active_tab,
        'divisions': div_page_obj,
        'page_obj': div_page_obj,
        'cities': city_page_obj,
        'city_page_obj': city_page_obj,
        'city_filter_options': city_filter_options,
        'selected_city_obj': selected_city_obj,
        'zones': zones,
        'states': states,
        'kpis': kpis,
        'q': q,
        'zone': zone,
        'city_id': city_id,
        'div_active': div_active,
        'city_q': city_q,
        'state': state,
        'city_active': city_active,
        'quick_city_form': CityForm(),
    })


@viewer_or_admin_required
def division_list(request):
    return _render_divisions_and_cities(request, default_tab='divisions')


@admin_required
def division_create(request):
    next_url = get_safe_next_url(request)
    if request.method == 'POST':
        form = DivisionForm(request.POST)
        if form.is_valid():
            div = form.save()
            invalidate_dashboard_cache()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.CREATE,
                module='Divisions',
                transaction_id=div.division_code,
                updated_value={
                    'division_name': div.division_name,
                    'division_code': div.division_code,
                    'city': div.city.name if div.city else '',
                },
                remarks=f'Created division {div}',
                request=request,
            )
            messages.success(request, f'Division "{div.division_name}" created successfully.')
            return redirect(next_url or 'divisions:division_list')
    else:
        initial = {}
        if request.GET.get('city'):
            initial['city'] = request.GET.get('city')
        form = DivisionForm(initial=initial)
    return render(request, 'divisions/division_form.html', {
        'form': form,
        'mode': 'Create',
        'quick_city_form': CityForm(),
        'next_url': next_url or '',
    })


@admin_required
def division_edit(request, pk):
    div = get_object_or_404(Division, pk=pk)
    if request.method == 'POST':
        old = {
            'division_name': div.division_name,
            'in_charge': div.in_charge,
            'city': div.city.name if div.city else '',
            'is_active': div.is_active,
        }
        form = DivisionForm(request.POST, instance=div)
        if form.is_valid():
            div = form.save()
            invalidate_dashboard_cache()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Divisions',
                transaction_id=div.division_code,
                previous_value=old,
                updated_value={
                    'division_name': div.division_name,
                    'in_charge': div.in_charge,
                    'city': div.city.name if div.city else '',
                    'is_active': div.is_active,
                },
                remarks=f'Updated division {div}',
                request=request,
            )
            messages.success(request, f'Division "{div.division_name}" updated.')
            return redirect('divisions:division_detail', pk=div.pk)
    else:
        form = DivisionForm(instance=div)
    return render(request, 'divisions/division_form.html', {
        'form': form,
        'mode': 'Edit',
        'division': div,
        'quick_city_form': CityForm(),
        'next_url': '',
    })


@admin_required
@require_POST
def division_delete(request, pk):
    div = get_object_or_404(Division, pk=pk)
    div_name = div.division_name
    div_code = div.division_code
    next_url = get_safe_next_url(request)
    try:
        div.delete()
        invalidate_dashboard_cache()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CANCEL,
            module='Divisions',
            transaction_id=div_code,
            previous_value={'division_name': div_name, 'division_code': div_code},
            remarks=f'Deleted division {div_name} ({div_code})',
            request=request,
        )
        messages.success(request, f'Division "{div_name}" deleted.')
        return redirect(next_url or 'divisions:division_list')
    except ProtectedError:
        messages.error(
            request,
            f'Cannot delete division "{div_name}" because departments, railway lines, storage locations, inventory items, or transactions are linked to it. Edit it to Inactive instead.',
        )
        if next_url:
            return redirect(next_url)
        return redirect('divisions:division_detail', pk=pk)


@viewer_or_admin_required
def division_detail(request, pk):
    selected_div_id = request.GET.get('division', '').strip()
    if selected_div_id and selected_div_id.isdigit() and int(selected_div_id) != pk:
        return redirect(f"/divisions/{int(selected_div_id)}/?{request.GET.urlencode()}")

    division = get_object_or_404(
        _annotate_division_metrics(Division.objects.select_related('city')),
        pk=pk,
    )
    division.received_qty = (
        InwardReceipt.objects.filter(
            receiving_division=division,
            inspection_status__in=[
                InwardReceipt.InspectionStatus.APPROVED,
                InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
            ],
        ).aggregate(total=Coalesce(Sum('accepted_quantity'), Value(0)))['total']
    )

    items_qs = InventoryItem.objects.filter(division=division).select_related(
        'category', 'department', 'railway_line', 'storage_location'
    )

    dept_id = request.GET.get('department', '').strip()
    cat_id = request.GET.get('category', '').strip()
    line_id = request.GET.get('railway_line', '').strip()
    status = request.GET.get('status', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    dept_pk = parse_int_param(dept_id)
    cat_pk = parse_int_param(cat_id)
    line_pk = parse_int_param(line_id)
    start_dt, end_dt_excl = date_range_bounds(start_date, end_date)

    if dept_pk:
        items_qs = items_qs.filter(department_id=dept_pk)
    if cat_pk:
        items_qs = items_qs.filter(category_id=cat_pk)
    if line_pk:
        items_qs = items_qs.filter(railway_line_id=line_pk)
    if status:
        items_qs = items_qs.filter(inventory_status=status)
    if start_dt:
        items_qs = items_qs.filter(created_at__gte=start_dt)
    if end_dt_excl:
        items_qs = items_qs.filter(created_at__lt=end_dt_excl)

    paginator = Paginator(items_qs.order_by('inventory_id'), get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))

    departments_qs = Department.objects.filter(division=division).annotate(
        item_count=Count('inventory_items', distinct=True),
        total_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
        avail_qty=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
    ).order_by('department_name')

    lines_qs = RailwayLine.objects.filter(division=division).select_related('department').annotate(
        item_count=Count('inventory_items', distinct=True),
        total_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
        avail_qty=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
    ).order_by('line_name')

    return render(request, 'divisions/division_detail.html', {
        'division': division,
        'all_divisions': Division.objects.filter(is_active=True),
        'departments': Department.objects.filter(division=division, is_active=True),
        'departments_list': departments_qs,
        'lines': RailwayLine.objects.filter(division=division, is_active=True),
        'lines_list': lines_qs,
        'categories': ItemCategory.objects.filter(is_active=True),
        'status_choices': InventoryItem.Status.choices,
        'page_obj': page_obj,
        'filters': {
            'department': dept_id,
            'category': cat_id,
            'railway_line': line_id,
            'status': status,
            'start_date': start_date,
            'end_date': end_date,
        },
    })


@viewer_or_admin_required
def city_list(request):
    return _render_divisions_and_cities(request, default_tab='cities')


@admin_required
def city_create(request):
    next_url = get_safe_next_url(request)
    if request.method == 'POST':
        form = CityForm(request.POST)
        if form.is_valid():
            city = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.CREATE,
                module='Cities',
                transaction_id=city.code or city.name,
                updated_value={'name': city.name, 'state': city.state, 'code': city.code},
                remarks=f'Created city {city.name}',
                request=request,
            )
            messages.success(request, f'City "{city.name}" added.')
            return redirect(next_url or f"{reverse('divisions:division_list')}?tab=cities")
    else:
        form = CityForm()
    return render(request, 'divisions/city_form.html', {
        'form': form,
        'mode': 'Add',
        'next_url': next_url or '',
    })


@admin_required
@require_POST
def city_quick_create(request):
    form = CityForm(request.POST)
    if form.is_valid():
        city = form.save()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CREATE,
            module='Cities',
            transaction_id=city.code or city.name,
            updated_value={'name': city.name, 'state': city.state, 'code': city.code},
            remarks=f'Quick-created city {city.name}',
            request=request,
        )
        return JsonResponse({
            'id': city.pk,
            'name': city.name,
            'code': city.code,
            'state': city.state,
            'label': str(city),
        }, status=201)
    return JsonResponse({'errors': form.errors}, status=400)


@admin_required
def city_edit(request, pk):
    city = get_object_or_404(City, pk=pk)
    if request.method == 'POST':
        old = {'name': city.name, 'state': city.state, 'code': city.code, 'is_active': city.is_active}
        form = CityForm(request.POST, instance=city)
        if form.is_valid():
            city = form.save()
            log_activity(
                user=request.user,
                action=ActivityLog.Action.UPDATE,
                module='Cities',
                transaction_id=city.code or city.name,
                previous_value=old,
                updated_value={'name': city.name, 'state': city.state, 'code': city.code, 'is_active': city.is_active},
                remarks=f'Updated city {city.name}',
                request=request,
            )
            messages.success(request, f'City "{city.name}" updated.')
            return redirect('divisions:city_detail', pk=city.pk)
    else:
        form = CityForm(instance=city)
    return render(request, 'divisions/city_form.html', {'form': form, 'mode': 'Edit', 'city': city})


@viewer_or_admin_required
def city_detail(request, pk):
    city = get_object_or_404(City, pk=pk)
    div_qs = _annotate_division_metrics(Division.objects.filter(city=city))
    city_agg = InventoryItem.objects.filter(division__city=city).aggregate(
        total_qty=Coalesce(Sum('total_quantity'), Value(0)),
        avail_qty=Coalesce(Sum('available_quantity'), Value(0)),
        issued_qty=Coalesce(Sum('issued_quantity'), Value(0)),
        faulty_qty=Coalesce(Sum('faulty_quantity'), Value(0)),
    )
    paginator = Paginator(div_qs, get_page_size())
    page_obj = paginator.get_page(request.GET.get('page'))
    city_kpis = {
        'division_count': paginator.count,
        'total_qty': city_agg['total_qty'],
        'avail_qty': city_agg['avail_qty'],
        'issued_qty': city_agg['issued_qty'],
        'faulty_qty': city_agg['faulty_qty'],
    }
    return render(request, 'divisions/city_detail.html', {
        'city': city,
        'divisions': page_obj,
        'page_obj': page_obj,
        'city_kpis': city_kpis,
    })


@admin_required
@require_POST
def city_delete(request, pk):
    city = get_object_or_404(City, pk=pk)
    city_name = city.name
    next_url = get_safe_next_url(request)
    try:
        city.delete()
        log_activity(
            user=request.user,
            action=ActivityLog.Action.CANCEL,
            module='Cities',
            transaction_id=city_name,
            previous_value={'name': city_name},
            remarks=f'Deleted unused city {city_name}',
            request=request,
        )
        messages.success(request, f'City "{city_name}" deleted.')
        return redirect(next_url or f"{reverse('divisions:division_list')}?tab=cities")
    except ProtectedError:
        messages.error(
            request,
            f'Cannot delete city "{city_name}" because one or more divisions are assigned to it.',
        )
        if next_url:
            return redirect(next_url)
        return redirect('divisions:city_detail', pk=pk)


@viewer_or_admin_required
def division_dependencies_api(request):
    division_pk = parse_int_param(request.GET.get('division_id'))
    if not division_pk:
        return JsonResponse({'departments': [], 'lines': [], 'storage_locations': [], 'railway_zone': ''})
    div_row = Division.objects.filter(pk=division_pk).values('railway_zone').first()
    depts = list(
        Department.objects.filter(division_id=division_pk, is_active=True)
        .order_by('department_name')
        .values('id', 'department_name', 'department_code')
    )
    lines = list(
        RailwayLine.objects.filter(division_id=division_pk, is_active=True)
        .order_by('line_name')
        .values('id', 'line_name', 'line_code')
    )
    stores = list(
        StorageLocation.objects.filter(division_id=division_pk, is_active=True)
        .order_by('name')
        .values('id', 'name', 'code', 'station_name')
    )
    return JsonResponse({
        'railway_zone': div_row['railway_zone'] if div_row else '',
        'departments': [{'id': d['id'], 'label': f"{d['department_name']} ({d['department_code']})"} for d in depts],
        'lines': [{'id': l['id'], 'label': f"{l['line_name']} ({l['line_code']})"} for l in lines],
        'storage_locations': [
            {
                'id': s['id'],
                'label': f"{s['name']} ({s['code']})",
                'name': s['name'],
                'station_name': s['station_name'] or '',
            }
            for s in stores
        ],
    })
