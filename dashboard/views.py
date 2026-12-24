from datetime import date
from django.core.cache import cache
from django.db.models import Count, F, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.shortcuts import render
from django.utils import timezone

from accounts.permissions import viewer_or_admin_required
from departments.models import Department
from divisions.models import City, Division
from inventory.models import InventoryItem, ItemCategory, StockLedger
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from railway_lines.models import RailwayLine
from returns.models import ReturnedFaultyItem
from transfers.models import InterDivisionTransfer


def _last_n_months(n: int = 6):
    today = timezone.localdate()
    year, month = today.year, today.month
    months = []
    for _ in range(n):
        months.append(date(year, month, 1))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    months.reverse()
    return months


@viewer_or_admin_required
def dashboard_index(request):
    today = timezone.localdate()

    low_stock_qs = InventoryItem.low_stock_queryset().select_related('division', 'category')

    cached_summary = cache.get('dashboard_kpis_payload_v1')
    if cached_summary is not None:
        kpis, charts_payload = cached_summary
    else:
        # 11 Summary KPI Cards
        inv_agg = InventoryItem.objects.aggregate(
            total_items=Count('id'),
            total_qty=Coalesce(Sum('total_quantity'), Value(0)),
            available_qty=Coalesce(Sum('available_quantity'), Value(0)),
            issued_qty=Coalesce(Sum('issued_quantity'), Value(0)),
            returned_inspection_qty=Coalesce(Sum('returned_inspection_quantity'), Value(0)),
            faulty_qty=Coalesce(Sum('faulty_quantity'), Value(0)),
            under_repair_qty=Coalesce(Sum('under_repair_quantity'), Value(0)),
            in_transit_qty=Coalesce(Sum('in_transit_quantity'), Value(0)),
        )
        received_qty = InwardReceipt.objects.filter(
            inspection_status__in=[
                InwardReceipt.InspectionStatus.APPROVED,
                InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
            ]
        ).aggregate(total=Coalesce(Sum('accepted_quantity'), Value(0)))['total']

        total_returned_qty = ReturnedFaultyItem.objects.aggregate(
            total=Coalesce(Sum('returned_quantity'), Value(0))
        )['total']

        overdue_issues_count = OutgoingIssue.objects.filter(
            expected_return_date__lt=today,
            quantity_returned__lt=F('quantity_issued'),
        ).exclude(status__in=[OutgoingIssue.Status.FULLY_RETURNED, OutgoingIssue.Status.CANCELLED]).count()

        kpis = {
            'total_items': inv_agg['total_items'],
            'total_quantity': inv_agg['total_qty'],
            'available_inventory': inv_agg['available_qty'],
            'issued_inventory': inv_agg['issued_qty'],
            'received_inventory': received_qty,
            'returned_inventory': total_returned_qty,
            'returned_inspection_qty': inv_agg['returned_inspection_qty'],
            'faulty_inventory': inv_agg['faulty_qty'],
            'under_repair_inventory': inv_agg['under_repair_qty'],
            'in_transit_inventory': inv_agg['in_transit_qty'],
            'low_stock_items': low_stock_qs.count(),
            'total_divisions': Division.objects.filter(is_active=True).count(),
            'total_departments': Department.objects.filter(is_active=True).count(),
            'overdue_issues_count': overdue_issues_count,
        }

        # Chart 1: Division-wise inventory distribution
        div_rows = (
            Division.objects.filter(is_active=True)
            .annotate(
                avail=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
                issued=Coalesce(Sum('inventory_items__issued_quantity'), Value(0)),
                faulty=Coalesce(Sum('inventory_items__faulty_quantity'), Value(0)),
                repair=Coalesce(Sum('inventory_items__under_repair_quantity'), Value(0)),
            )
            .order_by('division_name')[:10]
        )

        # Chart 2: Available vs Issued (and stock breakdown)
        avail_vs_issued = {
            'labels': ['Available', 'Issued', 'Faulty', 'Under Repair', 'Inspection', 'In Transit'],
            'values': [
                inv_agg['available_qty'],
                inv_agg['issued_qty'],
                inv_agg['faulty_qty'],
                inv_agg['under_repair_qty'],
                inv_agg['returned_inspection_qty'],
                inv_agg['in_transit_qty'],
            ],
        }

        # Chart 3 & Chart 7: Monthly Inward vs Outward & Monthly Movements (last 6 months)
        months = _last_n_months(6)
        start_month = months[0]

        def _monthly_sum(qs, date_field, sum_field):
            rows = (
                qs.filter(**{f'{date_field}__gte': start_month})
                .annotate(m=TruncMonth(date_field))
                .values('m')
                .annotate(total=Coalesce(Sum(sum_field), Value(0)))
            )
            return {(r['m'].year, r['m'].month): r['total'] for r in rows if r['m']}

        inward_monthly = _monthly_sum(
            InwardReceipt.objects.filter(
                inspection_status__in=[
                    InwardReceipt.InspectionStatus.APPROVED,
                    InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
                ]
            ),
            'received_date',
            'accepted_quantity',
        )
        outward_monthly = _monthly_sum(
            OutgoingIssue.objects.exclude(status=OutgoingIssue.Status.CANCELLED),
            'issue_date',
            'quantity_issued',
        )
        returns_monthly = _monthly_sum(ReturnedFaultyItem.objects.all(), 'return_date', 'returned_quantity')
        transfers_monthly = _monthly_sum(
            InterDivisionTransfer.objects.exclude(status__in=[InterDivisionTransfer.Status.CANCELLED, InterDivisionTransfer.Status.REJECTED]),
            'transfer_date',
            'quantity_transferred',
        )

        month_labels = [m.strftime('%b %Y') for m in months]
        inward_series = [inward_monthly.get((m.year, m.month), 0) for m in months]
        outward_series = [outward_monthly.get((m.year, m.month), 0) for m in months]
        returns_series = [returns_monthly.get((m.year, m.month), 0) for m in months]
        transfers_series = [transfers_monthly.get((m.year, m.month), 0) for m in months]

        # Chart 4: Faulty inventory statistics (by return reason)
        faulty_reason_rows = (
            ReturnedFaultyItem.objects.values('reason_for_return')
            .annotate(qty=Coalesce(Sum('returned_quantity'), Value(0)))
            .order_by('-qty')
        )
        reason_label_map = dict(ReturnedFaultyItem.ReturnReason.choices)
        faulty_stats = {
            'labels': [reason_label_map.get(r['reason_for_return'], r['reason_for_return']) for r in faulty_reason_rows],
            'values': [r['qty'] for r in faulty_reason_rows],
        }

        # Chart 5: Department-wise inventory
        dept_rows = (
            Department.objects.filter(is_active=True)
            .select_related('division')
            .annotate(
                avail=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
                issued=Coalesce(Sum('inventory_items__issued_quantity'), Value(0)),
            )
            .order_by('-avail', '-issued')[:10]
        )

        # Chart 6: Railway line-wise inventory
        line_rows = (
            RailwayLine.objects.filter(is_active=True)
            .annotate(
                avail=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
                issued=Coalesce(Sum('inventory_items__issued_quantity'), Value(0)),
                faulty=Coalesce(Sum('inventory_items__faulty_quantity'), Value(0)),
            )
            .order_by('-avail', '-issued')[:10]
        )

        charts_payload = {
            'division_chart': {
                'labels': [d.division_code for d in div_rows],
                'available': [d.avail for d in div_rows],
                'issued': [d.issued for d in div_rows],
                'faulty': [d.faulty for d in div_rows],
                'repair': [d.repair for d in div_rows],
            },
            'available_vs_issued': avail_vs_issued,
            'inward_vs_outward': {
                'labels': month_labels,
                'inward': inward_series,
                'outward': outward_series,
            },
            'faulty_stats': faulty_stats,
            'department_chart': {
                'labels': [f"{d.department_code} ({d.division.division_code})" for d in dept_rows],
                'available': [d.avail for d in dept_rows],
                'issued': [d.issued for d in dept_rows],
            },
            'line_chart': {
                'labels': [ln.line_code for ln in line_rows],
                'available': [ln.avail for ln in line_rows],
                'issued': [ln.issued for ln in line_rows],
                'faulty': [ln.faulty for ln in line_rows],
            },
            'monthly_movements': {
                'labels': month_labels,
                'inward': inward_series,
                'issued': outward_series,
                'returns': returns_series,
                'transfers': transfers_series,
            },
        }
        cache.set('dashboard_kpis_payload_v1', (kpis, charts_payload), 30)

    recent_ledger = StockLedger.objects.select_related('inventory_item', 'division', 'performed_by')[:8]
    recent_outgoing = OutgoingIssue.objects.select_related('inventory_item', 'division')[:6]
    recent_inward = InwardReceipt.objects.select_related('inventory_item', 'receiving_division')[:6]
    recent_faulty = ReturnedFaultyItem.objects.select_related('inventory_item', 'division')[:6]
    low_stock_alerts = low_stock_qs.order_by('available_quantity')[:8]

    return render(request, 'dashboard/index.html', {
        'kpis': kpis,
        'charts_payload': charts_payload,
        'recent_ledger': recent_ledger,
        'recent_outgoing': recent_outgoing,
        'recent_inward': recent_inward,
        'recent_faulty': recent_faulty,
        'low_stock_alerts': low_stock_alerts,
    })


@viewer_or_admin_required
def global_search(request):
    q = request.GET.get('q', '').strip()
    items = []
    outgoing = []
    inward = []
    returns = []
    transfers = []
    divisions = []
    cities = []
    categories = []
    departments = []
    lines = []

    if len(q) >= 2:
        from inventory.models import InventoryDeviceSerial
        items = InventoryItem.objects.select_related('category', 'division', 'department', 'railway_line').filter(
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
            | Q(category__name__icontains=q)
            | Q(division__division_name__icontains=q)
            | Q(division__city__name__icontains=q)
            | Q(department__department_name__icontains=q)
            | Q(railway_line__line_name__icontains=q)
        )[:30]

        outgoing = OutgoingIssue.objects.select_related('inventory_item', 'division', 'department', 'railway_line').filter(
            Q(transaction_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(recipient_name__icontains=q)
            | Q(employee_id__icontains=q)
            | Q(email__icontains=q)
            | Q(division__division_name__icontains=q)
            | Q(railway_line__line_name__icontains=q)
        )[:25]

        inward = InwardReceipt.objects.select_related('inventory_item', 'receiving_division').filter(
            Q(transaction_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(received_from__icontains=q)
            | Q(supplier_vendor__icontains=q)
            | Q(purchase_order_number__icontains=q)
        )[:25]

        returns = ReturnedFaultyItem.objects.select_related('inventory_item', 'division').filter(
            Q(transaction_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(serial_number__icontains=q)
            | Q(returned_by_name__icontains=q)
            | Q(employee_id__icontains=q)
            | Q(email__icontains=q)
        )[:25]

        transfers = InterDivisionTransfer.objects.select_related(
            'inventory_item', 'sending_division', 'receiving_division'
        ).filter(
            Q(transfer_id__icontains=q)
            | Q(inventory_item__inventory_id__icontains=q)
            | Q(inventory_item__item_name__icontains=q)
            | Q(sending_division__division_name__icontains=q)
            | Q(receiving_division__division_name__icontains=q)
        )[:20]

        divisions = Division.objects.select_related('city').filter(
            Q(division_name__icontains=q)
            | Q(division_code__icontains=q)
            | Q(railway_zone__icontains=q)
            | Q(city__name__icontains=q)
        )[:15]
        cities = City.objects.filter(
            Q(name__icontains=q) | Q(code__icontains=q) | Q(state__icontains=q)
        )[:15]
        categories = ItemCategory.objects.filter(
            Q(name__icontains=q) | Q(code__icontains=q)
        )[:15]
        departments = Department.objects.select_related('division').filter(
            Q(department_name__icontains=q) | Q(department_code__icontains=q)
        )[:15]
        lines = RailwayLine.objects.select_related('division').filter(
            Q(line_name__icontains=q) | Q(line_code__icontains=q) | Q(station_location__icontains=q)
        )[:15]

    total_hits = (
        len(items) + len(outgoing) + len(inward) + len(returns) + len(transfers)
        + len(divisions) + len(cities) + len(categories) + len(departments) + len(lines)
    )

    return render(request, 'dashboard/global_search.html', {
        'q': q,
        'total_hits': total_hits,
        'items': items,
        'outgoing': outgoing,
        'inward': inward,
        'returns': returns,
        'transfers': transfers,
        'divisions': divisions,
        'cities': cities,
        'categories': categories,
        'departments': departments,
        'lines': lines,
    })
