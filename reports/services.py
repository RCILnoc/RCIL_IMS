from io import BytesIO
from django.db.models import Count, F, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from departments.models import Department
from divisions.models import Division
from inventory.models import InventoryItem, StockLedger
from inventory.utils import date_range_bounds, parse_date_param, parse_int_param
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from railway_lines.models import RailwayLine
from returns.models import ReturnedFaultyItem
from transfers.models import InterDivisionTransfer
from .models import GeneratedReport


def _apply_common_item_filters(qs, filters: dict):
    div_pk = parse_int_param(filters.get('division'))
    dept_pk = parse_int_param(filters.get('department'))
    line_pk = parse_int_param(filters.get('railway_line'))
    cat_pk = parse_int_param(filters.get('category'))
    start_dt, end_dt_excl = date_range_bounds(filters.get('start_date'), filters.get('end_date'))

    if div_pk:
        qs = qs.filter(division_id=div_pk)
    if dept_pk:
        qs = qs.filter(department_id=dept_pk)
    if line_pk:
        qs = qs.filter(railway_line_id=line_pk)
    if cat_pk:
        qs = qs.filter(category_id=cat_pk)
    if filters.get('item_name'):
        qs = qs.filter(item_name__icontains=filters['item_name'])
    if filters.get('status'):
        qs = qs.filter(inventory_status=filters['status'])
    if filters.get('has_available') == '1':
        qs = qs.filter(available_quantity__gt=0)
    if filters.get('has_issued') == '1':
        qs = qs.filter(issued_quantity__gt=0)
    if filters.get('faulty_repair') == '1':
        qs = qs.filter(Q(faulty_quantity__gt=0) | Q(under_repair_quantity__gt=0))
    if filters.get('low_stock') == '1':
        qs = InventoryItem.low_stock_queryset(qs)
    if start_dt:
        qs = qs.filter(created_at__gte=start_dt)
    if end_dt_excl:
        qs = qs.filter(created_at__lt=end_dt_excl)
    return qs


def _slice_qs(qs, max_rows: int | None):
    if max_rows is not None and max_rows > 0:
        return qs[:max_rows]
    return qs.iterator(chunk_size=2000)


def build_report_dataset(report_type: str, filters: dict, *, max_rows: int | None = None, count_only: bool = False):
    """
    Returns (title, columns, rows) — or (title, columns, total_count) when count_only=True —
    for all 15 report types and Excel exports, safe at 1-10 lakh record scale.
    """
    RT = GeneratedReport.ReportType
    f = filters or {}
    div_pk = parse_int_param(f.get('division'))
    dept_pk = parse_int_param(f.get('department'))
    line_pk = parse_int_param(f.get('railway_line'))
    cat_pk = parse_int_param(f.get('category'))
    start_d = parse_date_param(f.get('start_date'))
    end_d = parse_date_param(f.get('end_date'))
    start_dt, end_dt_excl = date_range_bounds(f.get('start_date'), f.get('end_date'))

    if report_type in (RT.COMPLETE_INVENTORY, RT.AVAILABLE_STOCK, RT.LOW_STOCK):
        qs = _apply_common_item_filters(
            InventoryItem.objects.select_related(
                'category', 'division', 'department', 'railway_line', 'storage_location'
            ).prefetch_related('device_serials'),
            f,
        )
        if report_type == RT.AVAILABLE_STOCK:
            qs = qs.filter(available_quantity__gt=0).exclude(inventory_status=InventoryItem.Status.SCRAPPED)
            title = 'Available Stock Report'
        elif report_type == RT.LOW_STOCK:
            qs = InventoryItem.low_stock_queryset(qs)
            title = 'Low Stock Alert Report'
        else:
            title = 'Complete Inventory Master Report'

        cols = [
            'Inventory ID', 'Item Name', 'Category', 'Type', 'Part No', 'Serial No', 'Master Serial', 'Device Serial Numbers',
            'Vendor Name', 'PO No', 'Purchase Date', 'Warranty Expiry', 'Warranty Details',
            'Territory', 'Section', 'Department', 'Line/Section', 'Storage',
            'Initial Qty', 'Total Qty', 'Available', 'Availability (%)', 'Issued', 'Inspection', 'Faulty', 'Under Repair', 'In Transit',
            'Scrapped', 'Min Stock', 'Status', 'Condition',
        ]
        if count_only:
            return title, cols, qs.count()
        rows = [
            [
                i.inventory_id, i.item_name, i.category.name, i.get_item_type_display(),
                i.part_number, i.serial_number or '', i.master_serial_number or '',
                ', '.join(s.serial_number for s in i.device_serials.all()),
                i.vendor_name, i.purchase_order_number,
                str(i.purchase_date) if i.purchase_date else '',
                str(i.warranty_expiry_date) if i.warranty_expiry_date else '',
                i.warranty_details or '',
                i.division.division_name, i.railway_zone,
                i.department.department_name, i.railway_line.line_name if i.railway_line else '',
                i.storage_location.name if i.storage_location else i.station_location,
                i.initial_stock_quantity, i.total_quantity, i.available_quantity,
                f'{i.stock_availability_pct}% ({i.stock_availability_color.title()})',
                i.issued_quantity, i.returned_inspection_quantity, i.faulty_quantity, i.under_repair_quantity,
                i.in_transit_quantity, i.scrapped_quantity, i.minimum_stock_level,
                i.get_inventory_status_display(), i.get_inventory_condition_display(),
            ]
            for i in _slice_qs(qs.order_by('inventory_id'), max_rows)
        ]
        return title, cols, rows

    if report_type == RT.OUTGOING_INVENTORY:
        qs = OutgoingIssue.objects.select_related('inventory_item', 'division', 'department', 'railway_line', 'issued_by')
        if div_pk:
            qs = qs.filter(division_id=div_pk)
        if dept_pk:
            qs = qs.filter(department_id=dept_pk)
        if line_pk:
            qs = qs.filter(railway_line_id=line_pk)
        if cat_pk:
            qs = qs.filter(inventory_item__category_id=cat_pk)
        if f.get('item_name'):
            qs = qs.filter(inventory_item__item_name__icontains=f['item_name'])
        if f.get('status') == OutgoingIssue.Status.OVERDUE:
            qs = qs.filter(
                expected_return_date__lt=timezone.localdate(),
                quantity_returned__lt=F('quantity_issued'),
            ).exclude(status__in=[OutgoingIssue.Status.FULLY_RETURNED, OutgoingIssue.Status.CANCELLED])
        elif f.get('status'):
            qs = qs.filter(status=f['status'])
        if f.get('pending') == '1':
            qs = qs.filter(quantity_returned__lt=F('quantity_issued')).exclude(
                status__in=[OutgoingIssue.Status.FULLY_RETURNED, OutgoingIssue.Status.CANCELLED]
            )
        if start_d:
            qs = qs.filter(issue_date__gte=start_d)
        if end_d:
            qs = qs.filter(issue_date__lte=end_d)
        cols = [
            'Tx ID', 'Inventory ID', 'Item Name', 'Serial No', 'Qty Issued', 'Qty Returned',
            'Recipient Name', 'Employee ID', 'Email', 'Designation', 'Territory',
            'Department', 'Line/Section', 'Station', 'Issue Date', 'Expected Return',
            'Actual Return', 'Issued By', 'Status', 'Purpose',
        ]
        if count_only:
            return 'Outgoing Inventory Report', cols, qs.count()
        rows = [
            [
                o.transaction_id, o.inventory_item.inventory_id, o.inventory_item.item_name,
                o.serial_number, o.quantity_issued, o.quantity_returned,
                o.recipient_name, o.employee_id, o.email, o.designation,
                o.division.division_name, o.department.department_name,
                o.railway_line.line_name if o.railway_line else '', o.station_location,
                str(o.issue_date), str(o.expected_return_date or ''), str(o.actual_return_date or ''),
                o.issued_by.username if o.issued_by else 'System',
                o.effective_status_label, o.purpose_of_issue,
            ]
            for o in _slice_qs(qs.order_by('-issue_date', '-id'), max_rows)
        ]
        return 'Outgoing Inventory Report', cols, rows

    if report_type == RT.INWARD_INVENTORY:
        qs = InwardReceipt.objects.select_related(
            'inventory_item', 'item_category', 'receiving_division', 'department', 'railway_line', 'received_by'
        )
        if div_pk:
            qs = qs.filter(receiving_division_id=div_pk)
        if dept_pk:
            qs = qs.filter(department_id=dept_pk)
        if line_pk:
            qs = qs.filter(railway_line_id=line_pk)
        if cat_pk:
            qs = qs.filter(item_category_id=cat_pk)
        if f.get('item_name'):
            qs = qs.filter(inventory_item__item_name__icontains=f['item_name'])
        if f.get('status'):
            qs = qs.filter(inspection_status=f['status'])
        if f.get('accepted_only') == '1':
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
        cols = [
            'Tx ID', 'Inventory ID', 'Item Name', 'Category', 'Inward Type',
            'Qty Received', 'Accepted Qty', 'Rejected Qty', 'Received From',
            'Supplier/Vendor', 'PO No', 'Invoice No', 'Receiving Territory',
            'Department', 'Line/Section', 'Location', 'Received Date',
            'Reason', 'Inspection Status', 'Received By',
        ]
        if count_only:
            return 'Inward Inventory Report', cols, qs.count()
        rows = [
            [
                r.transaction_id, r.inventory_item.inventory_id, r.inventory_item.item_name,
                r.item_category.name, r.get_inward_type_display(), r.quantity_received,
                r.accepted_quantity, r.rejected_quantity, r.received_from, r.supplier_vendor,
                r.purchase_order_number, r.invoice_number, r.receiving_division.division_name,
                r.department.department_name, r.railway_line.line_name if r.railway_line else '',
                r.receiving_location, str(r.received_date), r.reason_for_receiving,
                r.get_inspection_status_display(), r.received_by.username if r.received_by else 'System',
            ]
            for r in _slice_qs(qs.order_by('-received_date', '-id'), max_rows)
        ]
        return 'Inward Inventory Report', cols, rows

    if report_type in (RT.RETURNED_INVENTORY, RT.FAULTY_INVENTORY, RT.REPAIR_MAINTENANCE):
        qs = ReturnedFaultyItem.objects.select_related(
            'inventory_item', 'division', 'department', 'railway_line', 'received_by', 'inspected_by'
        )
        if report_type == RT.FAULTY_INVENTORY:
            qs = qs.filter(
                Q(repair_status__in=[
                    ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
                    ReturnedFaultyItem.RepairStatus.UNDER_REPAIR,
                    ReturnedFaultyItem.RepairStatus.SENT_TO_VENDOR,
                    ReturnedFaultyItem.RepairStatus.BEYOND_REPAIR,
                    ReturnedFaultyItem.RepairStatus.SCRAPPED,
                ]) | Q(reason_for_return__in=[
                    ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
                    ReturnedFaultyItem.ReturnReason.PHYSICALLY_DAMAGED,
                    ReturnedFaultyItem.ReturnReason.NOT_WORKING,
                ])
            )
            title = 'Faulty Inventory Report'
        elif report_type == RT.REPAIR_MAINTENANCE:
            qs = qs.filter(
                repair_status__in=[
                    ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
                    ReturnedFaultyItem.RepairStatus.UNDER_REPAIR,
                    ReturnedFaultyItem.RepairStatus.SENT_TO_VENDOR,
                    ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
                    ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
                    ReturnedFaultyItem.RepairStatus.BEYOND_REPAIR,
                ]
            )
            title = 'Repair and Maintenance Report'
        else:
            title = 'Returned Inventory Report'

        if div_pk:
            qs = qs.filter(division_id=div_pk)
        if dept_pk:
            qs = qs.filter(department_id=dept_pk)
        if line_pk:
            qs = qs.filter(railway_line_id=line_pk)
        if cat_pk:
            qs = qs.filter(inventory_item__category_id=cat_pk)
        if f.get('item_name'):
            qs = qs.filter(inventory_item__item_name__icontains=f['item_name'])
        if f.get('repair_status') or f.get('status'):
            qs = qs.filter(repair_status=f.get('repair_status') or f.get('status'))
        bucket = (f.get('bucket') or '').strip().upper()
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
        if f.get('faulty_only') == '1':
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

        cols = [
            'Tx ID', 'Inventory ID', 'Item Name', 'Serial No', 'Returned Qty',
            'Returned By', 'Employee ID', 'Territory', 'Department', 'Line/Section',
            'Return Date', 'Reason for Return', 'Fault Description', 'Physical Condition',
            'Repair Status', 'Inspected By', 'Inspection Remarks',
        ]
        if count_only:
            return title, cols, qs.count()
        rows = [
            [
                r.transaction_id, r.inventory_item.inventory_id, r.inventory_item.item_name,
                r.serial_number, r.returned_quantity, r.returned_by_name, r.employee_id,
                r.division.division_name, r.department.department_name,
                r.railway_line.line_name if r.railway_line else '', str(r.return_date),
                r.get_reason_for_return_display(), r.fault_description,
                r.get_physical_condition_display(), r.get_repair_status_display(),
                r.inspected_by.username if r.inspected_by else 'Pending',
                r.inspection_remarks,
            ]
            for r in _slice_qs(qs.order_by('-return_date', '-id'), max_rows)
        ]
        return title, cols, rows

    if report_type == RT.DIVISION_WISE:
        qs = Division.objects.select_related('city').all()
        if div_pk:
            qs = qs.filter(id=div_pk)
        qs = qs.annotate(
            item_cnt=Count('inventory_items', distinct=True),
            total_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
            avail_qty=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
            issued_qty=Coalesce(Sum('inventory_items__issued_quantity'), Value(0)),
            insp_qty=Coalesce(Sum('inventory_items__returned_inspection_quantity'), Value(0)),
            faulty_qty=Coalesce(Sum('inventory_items__faulty_quantity'), Value(0)),
            repair_qty=Coalesce(Sum('inventory_items__under_repair_quantity'), Value(0)),
            transit_qty=Coalesce(Sum('inventory_items__in_transit_quantity'), Value(0)),
        ).order_by('division_name')
        cols = [
            'Territory Code', 'Territory Name', 'City', 'Section', 'In-Charge', 'Items',
            'Total Qty', 'Available', 'Issued', 'Inspection', 'Faulty', 'Under Repair', 'In Transit',
        ]
        if count_only:
            return 'Territory-Wise Inventory Report', cols, qs.count()
        rows = [
            [
                d.division_code, d.division_name, d.city.name if d.city else '', d.railway_zone, d.in_charge,
                d.item_cnt, d.total_qty, d.avail_qty, d.issued_qty,
                d.insp_qty, d.faulty_qty, d.repair_qty, d.transit_qty,
            ]
            for d in _slice_qs(qs, max_rows)
        ]
        return 'Territory-Wise Inventory Report', cols, rows

    if report_type == RT.DEPARTMENT_WISE:
        qs = Department.objects.select_related('division')
        if div_pk:
            qs = qs.filter(division_id=div_pk)
        if dept_pk:
            qs = qs.filter(id=dept_pk)
        qs = qs.annotate(
            item_cnt=Count('inventory_items', distinct=True),
            total_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
            avail_qty=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
            issued_qty=Coalesce(Sum('inventory_items__issued_quantity'), Value(0)),
            faulty_qty=Coalesce(Sum('inventory_items__faulty_quantity'), Value(0)),
            repair_qty=Coalesce(Sum('inventory_items__under_repair_quantity'), Value(0)),
        ).order_by('division__division_name', 'department_name')
        cols = [
            'Dept Code', 'Department Name', 'Territory', 'In-Charge', 'Items',
            'Total Qty', 'Available', 'Issued', 'Faulty', 'Under Repair',
        ]
        if count_only:
            return 'Department-Wise Inventory Report', cols, qs.count()
        rows = [
            [
                dept.department_code, dept.department_name, dept.division.division_name,
                dept.in_charge, dept.item_cnt, dept.total_qty, dept.avail_qty,
                dept.issued_qty, dept.faulty_qty, dept.repair_qty,
            ]
            for dept in _slice_qs(qs, max_rows)
        ]
        return 'Department-Wise Inventory Report', cols, rows

    if report_type == RT.LINE_WISE:
        qs = RailwayLine.objects.select_related('division', 'department')
        if div_pk:
            qs = qs.filter(division_id=div_pk)
        if line_pk:
            qs = qs.filter(id=line_pk)
        qs = qs.annotate(
            item_cnt=Count('inventory_items', distinct=True),
            total_qty=Coalesce(Sum('inventory_items__total_quantity'), Value(0)),
            avail_qty=Coalesce(Sum('inventory_items__available_quantity'), Value(0)),
            issued_qty=Coalesce(Sum('inventory_items__issued_quantity'), Value(0)),
            faulty_qty=Coalesce(Sum('inventory_items__faulty_quantity'), Value(0)),
        ).order_by('division__division_name', 'line_name')
        cols = [
            'Line Code', 'Line / Section Name', 'Territory', 'Department',
            'Station / HQ', 'Purpose', 'Assigned Items', 'Total Qty', 'Available', 'Issued', 'Faulty',
        ]
        if count_only:
            return 'Railway Line-Wise Inventory Report', cols, qs.count()
        rows = [
            [
                ln.line_code, ln.line_name, ln.division.division_name,
                ln.department.department_name if ln.department else '',
                ln.station_location, ln.inventory_purpose,
                ln.item_cnt, ln.total_qty, ln.avail_qty, ln.issued_qty, ln.faulty_qty,
            ]
            for ln in _slice_qs(qs, max_rows)
        ]
        return 'Railway Line-Wise Inventory Report', cols, rows

    if report_type == RT.EMPLOYEE_WISE:
        qs = OutgoingIssue.objects.exclude(status=OutgoingIssue.Status.CANCELLED)
        if div_pk:
            qs = qs.filter(division_id=div_pk)
        if dept_pk:
            qs = qs.filter(department_id=dept_pk)
        if start_d:
            qs = qs.filter(issue_date__gte=start_d)
        if end_d:
            qs = qs.filter(issue_date__lte=end_d)
        grouped = (
            qs.values('employee_id', 'recipient_name', 'email', 'designation', 'division__division_name', 'department__department_name')
            .annotate(
                tx_count=Count('id'),
                qty_issued=Coalesce(Sum('quantity_issued'), Value(0)),
                qty_returned=Coalesce(Sum('quantity_returned'), Value(0)),
            )
            .order_by('-qty_issued', 'recipient_name')
        )
        cols = [
            'Employee ID', 'Recipient Name', 'Email', 'Designation', 'Territory',
            'Department', 'Transactions', 'Total Issued Qty', 'Total Returned Qty', 'Pending Return Qty',
        ]
        if count_only:
            return 'Employee-Wise Issued Inventory Report', cols, grouped.count()
        rows = [
            [
                g['employee_id'], g['recipient_name'], g['email'], g['designation'],
                g['division__division_name'], g['department__department_name'],
                g['tx_count'], g['qty_issued'], g['qty_returned'],
                max(0, g['qty_issued'] - g['qty_returned']),
            ]
            for g in _slice_qs(grouped, max_rows)
        ]
        return 'Employee-Wise Issued Inventory Report', cols, rows

    if report_type == RT.TRANSFER_REPORT:
        qs = InterDivisionTransfer.objects.select_related(
            'inventory_item', 'sending_division', 'receiving_division', 'sending_department', 'receiving_department', 'authorized_by', 'received_by'
        )
        if div_pk:
            qs = qs.filter(Q(sending_division_id=div_pk) | Q(receiving_division_id=div_pk))
        if f.get('status'):
            qs = qs.filter(status=f['status'])
        if start_d:
            qs = qs.filter(transfer_date__gte=start_d)
        if end_d:
            qs = qs.filter(transfer_date__lte=end_d)
        cols = [
            'Transfer ID', 'Inventory ID', 'Item Name', 'Qty', 'Sending Territory',
            'Sending Dept', 'Receiving Territory', 'Receiving Dept', 'Transfer Date',
            'Reason', 'Authorized By', 'Received By', 'Status',
        ]
        if count_only:
            return 'Inter-Territory Transfer Report', cols, qs.count()
        rows = [
            [
                t.transfer_id, t.inventory_item.inventory_id, t.inventory_item.item_name,
                t.quantity_transferred, t.sending_division.division_name,
                t.sending_department.department_name, t.receiving_division.division_name,
                t.receiving_department.department_name, str(t.transfer_date), t.transfer_reason,
                t.authorized_by.username if t.authorized_by else '',
                t.received_by.username if t.received_by else '',
                t.get_status_display(),
            ]
            for t in _slice_qs(qs.order_by('-transfer_date', '-id'), max_rows)
        ]
        return 'Inter-Territory Transfer Report', cols, rows

    if report_type == RT.MOVEMENT_REPORT:
        qs = StockLedger.objects.select_related('inventory_item', 'division', 'performed_by')
        if div_pk:
            qs = qs.filter(division_id=div_pk)
        if cat_pk:
            qs = qs.filter(inventory_item__category_id=cat_pk)
        if f.get('item_name'):
            qs = qs.filter(inventory_item__item_name__icontains=f['item_name'])
        if start_dt:
            qs = qs.filter(created_at__gte=start_dt)
        if end_dt_excl:
            qs = qs.filter(created_at__lt=end_dt_excl)
        cols = [
            'Ledger ID', 'Inventory ID', 'Item Name', 'Movement Type', 'Reference ID',
            'Qty Changed', 'Avail Before', 'Avail After', 'Issued After', 'Faulty After',
            'Territory', 'Performed By', 'Timestamp', 'Remarks',
        ]
        if count_only:
            return 'Inventory Movement Report', cols, qs.count()
        effective_cap = max_rows or 1000
        rows = [
            [
                l.ledger_id, l.inventory_item.inventory_id, l.inventory_item.item_name,
                l.get_transaction_type_display(), l.reference_id, l.quantity_changed,
                l.available_before, l.available_after, l.issued_after, l.faulty_after,
                l.division.division_name, l.performed_by.username if l.performed_by else 'System',
                l.created_at.strftime('%Y-%m-%d %H:%M'), l.remarks,
            ]
            for l in qs.order_by('-created_at', '-id')[:effective_cap]
        ]
        return 'Inventory Movement Report', cols, rows

    # RT.MONTHLY_SUMMARY
    inw_qs = InwardReceipt.objects.filter(
        inspection_status__in=[InwardReceipt.InspectionStatus.APPROVED, InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED]
    )
    out_qs = OutgoingIssue.objects.exclude(status=OutgoingIssue.Status.CANCELLED)
    ret_qs = ReturnedFaultyItem.objects.all()
    trf_qs = InterDivisionTransfer.objects.exclude(
        status__in=[InterDivisionTransfer.Status.CANCELLED, InterDivisionTransfer.Status.REJECTED]
    )

    if div_pk:
        inw_qs = inw_qs.filter(receiving_division_id=div_pk)
        out_qs = out_qs.filter(division_id=div_pk)
        ret_qs = ret_qs.filter(division_id=div_pk)
        trf_qs = trf_qs.filter(Q(sending_division_id=div_pk) | Q(receiving_division_id=div_pk))
    if dept_pk:
        inw_qs = inw_qs.filter(department_id=dept_pk)
        out_qs = out_qs.filter(department_id=dept_pk)
        ret_qs = ret_qs.filter(department_id=dept_pk)
        trf_qs = trf_qs.filter(Q(sending_department_id=dept_pk) | Q(receiving_department_id=dept_pk))
    if start_d:
        inw_qs = inw_qs.filter(received_date__gte=start_d)
        out_qs = out_qs.filter(issue_date__gte=start_d)
        ret_qs = ret_qs.filter(return_date__gte=start_d)
        trf_qs = trf_qs.filter(transfer_date__gte=start_d)
    if end_d:
        inw_qs = inw_qs.filter(received_date__lte=end_d)
        out_qs = out_qs.filter(issue_date__lte=end_d)
        ret_qs = ret_qs.filter(return_date__lte=end_d)
        trf_qs = trf_qs.filter(transfer_date__lte=end_d)

    inw = inw_qs.annotate(m=TruncMonth('received_date')).values('m').annotate(qty=Coalesce(Sum('accepted_quantity'), Value(0)))
    out = out_qs.annotate(m=TruncMonth('issue_date')).values('m').annotate(qty=Coalesce(Sum('quantity_issued'), Value(0)))
    ret = ret_qs.annotate(m=TruncMonth('return_date')).values('m').annotate(qty=Coalesce(Sum('returned_quantity'), Value(0)))
    trf = trf_qs.annotate(m=TruncMonth('transfer_date')).values('m').annotate(qty=Coalesce(Sum('quantity_transferred'), Value(0)))

    month_map = {}
    for label, qs_m in [('inward', inw), ('outgoing', out), ('returns', ret), ('transfers', trf)]:
        for entry in qs_m:
            if not entry['m']:
                continue
            key = entry['m'].strftime('%Y-%m')
            month_map.setdefault(key, {'inward': 0, 'outgoing': 0, 'returns': 0, 'transfers': 0})
            month_map[key][label] = entry['qty']

    cols = ['Month', 'Inward Accepted Qty', 'Outgoing Issued Qty', 'Returned / Faulty Qty', 'Inter-Territory Transferred Qty']
    rows = [
        [k, v['inward'], v['outgoing'], v['returns'], v['transfers']]
        for k, v in sorted(month_map.items(), reverse=True)
    ]
    if count_only:
        return 'Monthly Inventory Summary Report', cols, len(rows)
    return 'Monthly Inventory Summary Report', cols, rows


def render_workbook_bytes(title: str, columns: list, rows: list, subtitle: str = '') -> bytes:
    """
    Builds a formatted Excel workbook using OpenPyXL write_only mode for low memory overhead
    across large exports (1-10 lakh scale).
    """
    from openpyxl.cell import WriteOnlyCell

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title='Report')

    navy_fill = PatternFill(start_color='0F2439', end_color='0F2439', fill_type='solid')
    header_fill = PatternFill(start_color='1E4D7B', end_color='1E4D7B', fill_type='solid')
    title_font = Font(name='Calibri', size=13, bold=True, color='FFFFFF')
    sub_font = Font(name='Calibri', size=10, italic=True, color='334155')
    header_font = Font(name='Calibri', size=10, bold=True, color='FFFFFF')

    title_cell = WriteOnlyCell(ws, value=f"MPLS NOC IMS - {title.upper()}")
    title_cell.font = title_font
    title_cell.fill = navy_fill
    ws.append([title_cell])

    sub_cell = WriteOnlyCell(ws, value=subtitle or f"Total Records: {len(rows)}")
    sub_cell.font = sub_font
    ws.append([sub_cell])
    ws.append([])

    header_cells = []
    for col_name in columns:
        hc = WriteOnlyCell(ws, value=col_name)
        hc.font = header_font
        hc.fill = header_fill
        hc.alignment = Alignment(horizontal='center', vertical='center')
        header_cells.append(hc)
    ws.append(header_cells)

    for row_vals in rows:
        ws.append(list(row_vals))

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
