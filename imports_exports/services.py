import json
import re
from datetime import date, datetime
from io import BytesIO
from pathlib import Path

import pandas as pd
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from audit.models import ActivityLog
from audit.services import log_activity
from departments.models import Department
from divisions.models import City, Division
from inventory.models import InventoryDeviceSerial, InventoryItem, ItemCategory, StockLedger
from inventory.services import (
    _create_ledger_entry,
    _snapshot_buckets,
    create_inventory_item_with_stock,
    issue_outgoing_inventory,
    record_inward_receipt,
    record_return_and_faulty,
    save_device_serial_numbers,
)
from inventory.utils import invalidate_dashboard_cache, validate_upload_size
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from railway_lines.models import RailwayLine, StorageLocation
from returns.models import ReturnedFaultyItem
from .models import ExcelImportLog


HEADER_ALIASES = {
    'item_category': 'category_code',
    'category': 'category_code',
    'division': 'division_code',
    'territory': 'division_code',
    'territory_code': 'division_code',
    'territory_name': 'division_name',
    'section': 'railway_zone',
    'zone': 'railway_zone',
    'department': 'department_code',
    'city_name': 'city',
    'line': 'line_code',
    'railway_line': 'line_code',
    'storage': 'storage_code',
    'storage_location': 'storage_code',
    'receiving_division': 'receiving_division_code',
    'receiving_territory': 'receiving_division_code',
    'receiving_territory_code': 'receiving_division_code',
    'vendor': 'vendor_name',
    'master_serial': 'master_serial_number',
    'lot_serial_number': 'master_serial_number',
    'warranty_terms': 'warranty_details',
    'po': 'purchase_order_number',
    'po_number': 'purchase_order_number',
    'purchase_order': 'purchase_order_number',
    'purchase_order_po': 'purchase_order_number',
    'initial_quantity': 'quantity',
    'initial_stock': 'quantity',
    'initial_stock_quantity': 'quantity',
    'device_serials': 'device_serial_numbers',
    'serial_numbers': 'device_serial_numbers',
    'serials': 'device_serial_numbers',
}

TEMPLATE_DEFINITIONS = {
    ExcelImportLog.ImportType.INVENTORY_MASTER: {
        'label': 'Inventory Master Template',
        'required': ['item_name', 'category_code', 'item_type', 'quantity', 'division_code', 'department_code'],
        'display_columns': [
            'inventory_id', 'item_name', 'item_description', 'category_code', 'category_name', 'item_type',
            'part_number', 'serial_number', 'master_serial_number', 'device_serial_numbers', 'manufacturer', 'model_number', 'unit_of_measurement',
            'quantity', 'minimum_stock_level', 'territory_code', 'territory_name', 'city', 'section',
            'department_code', 'department_name', 'line_code', 'line_name',
            'station_location', 'storage_code', 'purchase_order_number', 'vendor_name', 'purchase_date', 'warranty_expiry_date', 'warranty_details',
            'inventory_condition', 'remarks',
        ],
        'columns': [
            'inventory_id', 'item_name', 'item_description', 'category_code', 'category_name', 'item_type',
            'part_number', 'serial_number', 'master_serial_number', 'device_serial_numbers', 'manufacturer', 'model_number', 'unit_of_measurement',
            'quantity', 'minimum_stock_level', 'division_code', 'division_name', 'city', 'railway_zone',
            'department_code', 'department_name', 'line_code', 'line_name',
            'station_location', 'storage_code', 'purchase_order_number', 'vendor_name', 'purchase_date', 'warranty_expiry_date', 'warranty_details',
            'inventory_condition', 'remarks',
        ],
        'sample': [
            '', 'MPLS Core Router Card', '100G optical line card for NOC core', 'NET', 'Networking Hardware', 'CONSUMABLE',
            'PART-MPLS-100G', '', '', '', 'Cisco Systems', 'ASR-9904-LC', 'Nos',
            15, 3, 'NR-DEL', 'Northern Delhi Territory', 'New Delhi', 'Northern Section',
            'NOC', 'MPLS NOC Operations', 'DEL-UMB', 'Delhi - Ambala Main Line',
            'New Delhi NOC', 'DEL-STR-01', 'PO/RCIL/2026/001', 'Cisco India Partner', '2026-01-15', '2029-01-15', '3 Years OEM Onsite SLA',
            'NEW', 'Sample row (missing masters auto-created; device_serial_numbers takes semicolon-separated serials for qty > 1)',
        ],
    },
    ExcelImportLog.ImportType.OUTGOING: {
        'label': 'Outgoing Issue Template',
        'required': ['inventory_id', 'quantity_issued', 'recipient_name', 'employee_id', 'division_code', 'department_code', 'purpose_of_issue'],
        'display_columns': [
            'inventory_id', 'serial_number', 'quantity_issued', 'recipient_name', 'employee_id', 'email',
            'mobile_number', 'designation', 'territory_code', 'department_code', 'line_code',
            'station_location', 'issue_date', 'expected_return_date', 'purpose_of_issue', 'handover_remarks',
        ],
        'columns': [
            'inventory_id', 'serial_number', 'quantity_issued', 'recipient_name', 'employee_id', 'email',
            'mobile_number', 'designation', 'division_code', 'department_code', 'line_code',
            'station_location', 'issue_date', 'expected_return_date', 'purpose_of_issue', 'handover_remarks',
        ],
        'sample': [
            'INV-00001', '', 2, 'Amit Sharma', 'RLY-1042', 'amit.sharma@railtelindia.com',
            '9876543210', 'Senior NOC Engineer', 'NR-DEL', 'ST', 'DEL-UMB',
            'Panipat Jn', '2026-12-01', '2027-01-15', 'NOC PoP redundancy upgrade', 'Issued in good condition',
        ],
    },
    ExcelImportLog.ImportType.INWARD: {
        'label': 'Inward Receipt Template',
        'required': ['inventory_id', 'inward_type', 'quantity_received', 'received_from', 'receiving_division_code', 'department_code', 'receiving_location', 'reason_for_receiving'],
        'display_columns': [
            'inventory_id', 'item_name', 'category_code', 'category_name', 'item_type', 'part_number', 'serial_number',
            'inward_type', 'quantity_received', 'received_from', 'source_location',
            'supplier_vendor', 'purchase_order_number', 'invoice_number', 'receiving_territory_code',
            'territory_name', 'city', 'department_code', 'department_name', 'line_code', 'receiving_location',
            'received_date', 'reason_for_receiving', 'item_condition', 'inspection_status', 'accepted_quantity', 'remarks',
        ],
        'columns': [
            'inventory_id', 'item_name', 'category_code', 'category_name', 'item_type', 'part_number', 'serial_number',
            'inward_type', 'quantity_received', 'received_from', 'source_location',
            'supplier_vendor', 'purchase_order_number', 'invoice_number', 'receiving_division_code',
            'division_name', 'city', 'department_code', 'department_name', 'line_code', 'receiving_location',
            'received_date', 'reason_for_receiving', 'item_condition', 'inspection_status', 'accepted_quantity', 'remarks',
        ],
        'sample': [
            'INV-00001', 'MPLS Core Router Card', 'NET', 'Networking Hardware', 'CONSUMABLE', 'PART-MPLS-100G', '',
            'NEW_PURCHASE', 10, 'Central NOC Depot', 'Central Depot',
            'RailTel Vendors Ltd', 'PO-2026-881', 'INV-2026-445', 'NR-DEL',
            'Northern Delhi Territory', 'New Delhi', 'ST', 'Signal & Telecom', 'DEL-UMB', 'Delhi Central Store',
            '2026-12-01', 'Quarterly replenishment order', 'NEW', 'APPROVED', 10, 'Verified against PO',
        ],
    },
    ExcelImportLog.ImportType.RETURNS: {
        'label': 'Returned / Faulty Template',
        'required': ['inventory_id', 'returned_quantity', 'returned_by_name', 'division_code', 'department_code', 'reason_for_return'],
        'display_columns': [
            'inventory_id', 'outgoing_transaction_id', 'returned_quantity', 'return_source',
            'returned_by_name', 'employee_id', 'email', 'territory_code', 'department_code',
            'line_code', 'station_location', 'return_date', 'reason_for_return',
            'fault_description', 'physical_condition', 'final_remarks',
        ],
        'columns': [
            'inventory_id', 'outgoing_transaction_id', 'returned_quantity', 'return_source',
            'returned_by_name', 'employee_id', 'email', 'division_code', 'department_code',
            'line_code', 'station_location', 'return_date', 'reason_for_return',
            'fault_description', 'physical_condition', 'final_remarks',
        ],
        'sample': [
            'INV-00001', '', 1, 'FROM_ISSUED',
            'Amit Sharma', 'RLY-1042', 'amit.sharma@railtelindia.com', 'NR-DEL', 'ST',
            'DEL-UMB', 'Panipat Jn', '2026-12-02', 'FAULTY_EQUIPMENT',
            'Optical SFP Tx power degradation', 'FAULTY', 'Returned for bench testing',
        ],
    },
}


def build_template_bytes(import_type: str) -> bytes:
    schema = TEMPLATE_DEFINITIONS[import_type]
    cols = schema.get('display_columns') or schema['columns']
    wb = Workbook()
    ws = wb.active
    ws.title = 'Template'

    header_fill = PatternFill(start_color='0F2439', end_color='0F2439', fill_type='solid')
    for idx, col in enumerate(cols, start=1):
        c = ws.cell(row=1, column=idx, value=col)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = header_fill
        c.alignment = Alignment(horizontal='center')
        ws.column_dimensions[c.column_letter].width = max(len(col) + 4, 18)

    for idx, val in enumerate(schema['sample'], start=1):
        ws.cell(row=2, column=idx, value=val)

    ws_notes = wb.create_sheet('Instructions')
    ws_notes.cell(row=1, column=1, value='MPLS NOC IMS - Data Feeder Instructions').font = Font(bold=True, size=12)
    ws_notes.cell(row=3, column=1, value='Required Columns').font = Font(bold=True)
    req_display = [c.replace('division', 'territory') for c in schema['required']]
    ws_notes.cell(row=4, column=1, value=', '.join(req_display))
    ws_notes.cell(row=6, column=1, value='Notes').font = Font(bold=True)
    ws_notes.cell(row=7, column=1, value='1. Supported file formats: .xlsx, .xls, and .csv. Dates must use YYYY-MM-DD (or DD-MM-YYYY / DD/MM/YYYY).')
    ws_notes.cell(row=8, column=1, value='2. Missing Cities, Territories, Departments, Categories, Railway Lines, and Storage Locations can be auto-created during import.')
    ws_notes.cell(row=9, column=1, value='3. Both Territory headers (territory_code / section) and legacy headers (division_code / railway_zone) are accepted automatically.')
    ws_notes.cell(row=10, column=1, value='4. For multi-unit Inventory Master imports (quantity > 1), enter semicolon-separated values in device_serial_numbers (e.g. SN1; SN2; SN3).')

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _staging_path(batch_id: str) -> Path:
    staging_dir = Path(settings.MEDIA_ROOT) / 'import_staging'
    staging_dir.mkdir(parents=True, exist_ok=True)
    return staging_dir / f'{batch_id}.json'


def _clean_cell(val) -> str:
    if val is None:
        return ''
    try:
        if pd.isna(val):
            return ''
    except TypeError:
        pass
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return str(val).strip()
    s = str(val).strip()
    if s.lower() in ('nan', 'none', 'nat'):
        return ''
    if re.match(r'^\d+\.0$', s):
        s = s[:-2]
    return s


def _parse_int(val, field_name: str, min_val: int = 0) -> int:
    raw = _clean_cell(val)
    if raw == '':
        raise ValueError(f'{field_name} is required.')
    try:
        num_f = float(raw)
        if not num_f.is_integer():
            raise ValueError(f'{field_name} must be a whole number (got "{raw}").')
        num = int(num_f)
    except (TypeError, ValueError):
        raise ValueError(f'{field_name} must be a whole number (got "{raw}").')
    if num < min_val:
        raise ValueError(f'{field_name} must be >= {min_val} (got {num}).')
    return num


def _parse_date(val, field_name: str):
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except TypeError:
        pass
    if isinstance(val, (date, datetime)):
        return val.date() if isinstance(val, datetime) else val
    raw = str(val).strip()
    if not raw or raw.lower() in ('nan', 'nat', 'none'):
        return None
    raw_date = raw.split(' ')[0].split('T')[0]
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%Y/%m/%d'):
        try:
            return datetime.strptime(raw_date, fmt).date()
        except ValueError:
            continue
    raise ValueError(f'{field_name} has invalid date "{raw}". Use YYYY-MM-DD.')


def _normalize_column_name(col_name: str) -> str:
    clean = str(col_name).lstrip('\ufeff').strip().lower()
    norm = re.sub(r'[\s/\-]+', '_', clean).strip('_')
    return HEADER_ALIASES.get(norm, norm)


def _normalize_item_type(raw: str) -> str:
    upper = (raw or '').strip().upper()
    if upper in ('SERIALIZED ASSET', 'SERIALIZED_ASSET', 'SERIAL', 'SERIALIZED'):
        return 'SERIALIZED'
    if upper in ('CONSUMABLE STOCK', 'CONSUMABLE_STOCK', 'BULK', 'CONSUMABLE'):
        return 'CONSUMABLE'
    return upper


def _split_serial_list(raw: str) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in re.split(r'[;\r\n,|]+', raw) if part.strip()]


def parse_and_validate_excel(
    uploaded_file,
    import_type: str,
    user,
    *,
    auto_create_missing: bool = True,
    duplicate_mode: str = ExcelImportLog.DuplicateMode.FAIL,
) -> dict:
    """
    Fast, row-validated Excel parser that detects missing master records & missing items,
    prevents duplicates according to duplicate_mode, and stages clean create/update/skip/error lists.
    """
    schema = TEMPLATE_DEFINITIONS[import_type]
    file_name = uploaded_file.name
    validate_upload_size(uploaded_file, label='Spreadsheet file')
    ext = Path(file_name).suffix.lower()
    if ext not in ('.xlsx', '.xls', '.csv'):
        raise ValidationError('Only .xlsx, .xls, and .csv files are supported.')

    try:
        if ext == '.csv':
            try:
                df = pd.read_csv(uploaded_file, dtype=object, encoding='utf-8-sig')
            except UnicodeDecodeError:
                uploaded_file.seek(0)
                df = pd.read_csv(uploaded_file, dtype=object, encoding='latin-1')
        else:
            engine = 'openpyxl' if ext == '.xlsx' else 'xlrd'
            df = pd.read_excel(uploaded_file, engine=engine, dtype=object)
    except Exception as exc:
        raise ValidationError(f'Unable to read spreadsheet file: {exc}')

    df.columns = [_normalize_column_name(c) for c in df.columns]
    # Remove duplicate normalized columns if any by keeping first
    df = df.loc[:, ~df.columns.duplicated()]
    df = df.dropna(how='all')
    if df.empty:
        raise ValidationError('Uploaded file contains no data rows.')

    # Note: for Inward sheets, inventory_id column can exist even if individual cells are blank (auto-create)
    missing_cols = [c for c in schema['required'] if c not in df.columns]
    if missing_cols:
        friendly = [c.replace('division', 'territory') for c in missing_cols]
        raise ValidationError(f'Missing required column(s): {", ".join(friendly)}')

    # Preload master lookups into memory for O(1) validation on large sheets
    city_map = {c.name.strip().upper(): c for c in City.objects.all()}
    div_map = {d.division_code.strip().upper(): d for d in Division.objects.select_related('city').all()}
    cat_map = {c.code.strip().upper(): c for c in ItemCategory.objects.all()}
    cat_name_map = {c.name.strip().upper(): c for c in ItemCategory.objects.all()}
    dept_map = {(d.division_id, d.department_code.strip().upper()): d for d in Department.objects.all()}
    line_map = {ln.line_code.strip().upper(): ln for ln in RailwayLine.objects.all()}
    store_map = {(s.division_id, s.code.strip().upper()): s for s in StorageLocation.objects.all()}

    # Targeted batch lookups (O(upload_rows) instead of loading 1-10 lakh records into RAM)
    batch_inv_ids = (
        {_clean_cell(v).upper() for v in df['inventory_id'].tolist() if _clean_cell(v)}
        if 'inventory_id' in df.columns
        else set()
    )
    batch_serials = (
        {_clean_cell(v) for v in df['serial_number'].tolist() if _clean_cell(v)}
        if 'serial_number' in df.columns
        else set()
    )
    if 'device_serial_numbers' in df.columns:
        for cell_val in df['device_serial_numbers'].tolist():
            for sn_part in _split_serial_list(_clean_cell(cell_val)):
                batch_serials.add(sn_part)
    batch_item_names = (
        {_clean_cell(v) for v in df['item_name'].tolist() if _clean_cell(v)}
        if 'item_name' in df.columns
        else set()
    )
    batch_out_tx_ids = (
        {_clean_cell(v).upper() for v in df['outgoing_transaction_id'].tolist() if _clean_cell(v)}
        if 'outgoing_transaction_id' in df.columns
        else set()
    )

    item_q = Q()
    if batch_inv_ids:
        item_q |= Q(inventory_id__in=batch_inv_ids)
    if batch_serials:
        for sn_val in batch_serials:
            item_q |= Q(serial_number__iexact=sn_val)
    if batch_item_names:
        item_q |= Q(item_type=InventoryItem.ItemType.CONSUMABLE, item_name__in=batch_item_names)

    matched_items = (
        list(InventoryItem.objects.select_related('division', 'department', 'category').filter(item_q))
        if item_q
        else []
    )
    existing_device_serials = set()
    if batch_serials:
        dev_sn_q = Q()
        for sn_val in batch_serials:
            dev_sn_q |= Q(serial_number__iexact=sn_val)
        existing_device_serials = {
            s.lower()
            for s in InventoryDeviceSerial.objects.filter(dev_sn_q).values_list('serial_number', flat=True)
            if s
        }
    item_map = {i.inventory_id.strip().upper(): i for i in matched_items}
    item_by_serial = {i.serial_number.strip().lower(): i for i in matched_items if i.serial_number}
    consumable_match_map = {
        (i.item_name.strip().lower(), (i.part_number or '').strip().lower(), i.division_id, i.department_id): i
        for i in matched_items
        if i.item_type == InventoryItem.ItemType.CONSUMABLE
    }

    outgoing_map = (
        {
            o.transaction_id.strip().upper(): {
                'id': o.id,
                'item_id': o.inventory_item_id,
                'remaining': o.remaining_quantity,
            }
            for o in OutgoingIssue.objects.filter(transaction_id__in=batch_out_tx_ids).exclude(
                status=OutgoingIssue.Status.CANCELLED
            )
        }
        if batch_out_tx_ids
        else {}
    )

    # Track in-batch creations/duplicates in memory
    pending_cities = set()
    pending_categories = set()
    pending_divisions = {}   # div_code -> set of pending dept_codes
    pending_departments = set()
    pending_lines = set()
    pending_stores = set()
    pending_items = set()    # inv_ids or tuple keys queued for creation in this sheet

    seen_inv_ids = set()
    seen_serials = set()
    seen_consumable_keys = set()
    simulated_avail = {k: v.available_quantity for k, v in item_map.items()}
    simulated_issued = {k: v.issued_quantity for k, v in item_map.items()}

    valid_rows = []
    skipped_rows = []
    error_rows = []

    auto_created_preview = {
        'cities': [],
        'categories': [],
        'divisions': [],
        'departments': [],
        'lines': [],
        'storage_locations': [],
        'inventory_items': [],
    }

    col_indices = {col: idx for idx, col in enumerate(df.columns)}

    def get_col(row_tuple, col_name):
        pos = col_indices.get(col_name)
        if pos is None:
            return ''
        return row_tuple[pos + 1]  # +1 because itertuples index=True puts index at position 0

    for row_tuple in df.itertuples(index=True, name=None):
        excel_row_num = int(row_tuple[0]) + 2
        row_errors = []
        skip_reason = None
        row_action = 'CREATE'
        raw_dict = {col: _clean_cell(get_col(row_tuple, col)) for col in schema['columns'] if col in col_indices}

        try:
            if import_type == ExcelImportLog.ImportType.INVENTORY_MASTER:
                item_name = _clean_cell(get_col(row_tuple, 'item_name'))
                cat_code = _clean_cell(get_col(row_tuple, 'category_code')).upper()
                cat_name = _clean_cell(get_col(row_tuple, 'category_name'))
                item_type = _normalize_item_type(_clean_cell(get_col(row_tuple, 'item_type')))
                div_code = _clean_cell(get_col(row_tuple, 'division_code')).upper()
                div_name = _clean_cell(get_col(row_tuple, 'division_name'))
                city_name = _clean_cell(get_col(row_tuple, 'city'))
                zone_name = _clean_cell(get_col(row_tuple, 'railway_zone'))
                dept_code = _clean_cell(get_col(row_tuple, 'department_code')).upper()
                dept_name = _clean_cell(get_col(row_tuple, 'department_name'))
                inv_id = _clean_cell(get_col(row_tuple, 'inventory_id')).upper()
                serial_no = _clean_cell(get_col(row_tuple, 'serial_number'))
                dev_serial_list = _split_serial_list(_clean_cell(get_col(row_tuple, 'device_serial_numbers')))
                part_no = _clean_cell(get_col(row_tuple, 'part_number'))
                vendor_name = _clean_cell(get_col(row_tuple, 'vendor_name')) or _clean_cell(get_col(row_tuple, 'supplier_vendor'))
                po_number = _clean_cell(get_col(row_tuple, 'purchase_order_number'))
                line_code = _clean_cell(get_col(row_tuple, 'line_code')).upper()
                line_name = _clean_cell(get_col(row_tuple, 'line_name'))
                store_code = _clean_cell(get_col(row_tuple, 'storage_code')).upper()

                if not item_name:
                    row_errors.append('item_name is required.')
                if not cat_code:
                    row_errors.append('category_code is required.')
                if item_type not in ('CONSUMABLE', 'SERIALIZED'):
                    row_errors.append(f'item_type must be CONSUMABLE or SERIALIZED (got "{item_type}").')
                if not div_code:
                    row_errors.append('territory_code / division_code is required.')
                if not dept_code:
                    row_errors.append('department_code is required.')

                try:
                    qty = _parse_int(get_col(row_tuple, 'quantity'), 'quantity', 0)
                except ValueError as e:
                    row_errors.append(str(e))
                    qty = 0

                if dev_serial_list:
                    if qty <= 1:
                        row_errors.append('device_serial_numbers applies when quantity > 1 (use serial_number for quantity 1).')
                    elif len(dev_serial_list) != qty:
                        row_errors.append(f'Expected {qty} serial numbers in device_serial_numbers, got {len(dev_serial_list)}.')
                    seen_row_sn = set()
                    for sn_val in dev_serial_list:
                        sk = sn_val.lower()
                        if sk in seen_row_sn:
                            row_errors.append(f'Duplicate serial "{sn_val}" within device_serial_numbers.')
                        elif sk in seen_serials or sk in item_by_serial or sk in existing_device_serials:
                            row_errors.append(f'Serial "{sn_val}" in device_serial_numbers already exists.')
                        seen_row_sn.add(sk)
                elif item_type == 'SERIALIZED' and qty > 1:
                    row_errors.append('Serialized items with quantity > 1 must supply matching device_serial_numbers.')

                min_stock_raw = _clean_cell(get_col(row_tuple, 'minimum_stock_level'))
                if min_stock_raw == '':
                    min_stock = 0 if item_type == 'SERIALIZED' else 5
                else:
                    try:
                        min_stock = _parse_int(min_stock_raw, 'minimum_stock_level', 0)
                    except ValueError as e:
                        row_errors.append(str(e))
                        min_stock = 0

                if item_type == 'SERIALIZED' and qty <= 1 and not serial_no:
                    row_errors.append('serial_number is mandatory for single-unit SERIALIZED items.')
                if serial_no and serial_no.lower() in existing_device_serials:
                    row_errors.append(f'serial_number "{serial_no}" is already assigned to a device serial.')

                try:
                    p_date = _parse_date(get_col(row_tuple, 'purchase_date'), 'purchase_date')
                    w_date = _parse_date(get_col(row_tuple, 'warranty_expiry_date'), 'warranty_expiry_date')
                except ValueError as e:
                    row_errors.append(str(e))
                    p_date, w_date = None, None

                cond = (_clean_cell(get_col(row_tuple, 'inventory_condition')) or 'NEW').upper()
                if cond not in dict(InventoryItem.Condition.choices):
                    row_errors.append(f'Invalid inventory_condition "{cond}".')

                # Master data checks (with auto-create capability only when enabled)
                div_obj = div_map.get(div_code)
                if cat_code and cat_code not in cat_map and cat_code not in pending_categories:
                    if not auto_create_missing:
                        row_errors.append(f'Unknown category_code "{cat_code}".')

                if div_code and div_obj is None and div_code not in pending_divisions:
                    if not auto_create_missing:
                        row_errors.append(f'Unknown division_code "{div_code}".')
                elif div_obj is not None and dept_code:
                    if (div_obj.id, dept_code) not in dept_map and (div_code, dept_code) not in pending_departments:
                        if not auto_create_missing:
                            row_errors.append(f'department_code "{dept_code}" not found in division "{div_code}".')

                if line_code:
                    ln_obj = line_map.get(line_code)
                    if ln_obj is not None and div_obj is not None and ln_obj.division_id != div_obj.id:
                        row_errors.append(f'line_code "{line_code}" belongs to another division.')
                    elif ln_obj is None and line_code not in pending_lines and not auto_create_missing:
                        row_errors.append(f'Unknown line_code "{line_code}".')

                if store_code:
                    if div_obj is not None and (div_obj.id, store_code) not in store_map and (div_code, store_code) not in pending_stores:
                        if not auto_create_missing:
                            row_errors.append(f'storage_code "{store_code}" not found in division "{div_code}".')

                # Duplicate detection (within file & in database)
                existing_target = None
                if inv_id:
                    if inv_id in seen_inv_ids:
                        if duplicate_mode == ExcelImportLog.DuplicateMode.SKIP:
                            skip_reason = f'Duplicate inventory_id "{inv_id}" repeated in file.'
                        else:
                            row_errors.append(f'Duplicate inventory_id "{inv_id}" within uploaded file.')
                    elif inv_id in item_map:
                        existing_target = item_map[inv_id]
                if not existing_target and serial_no:
                    serial_key = serial_no.lower()
                    if serial_key in seen_serials:
                        if duplicate_mode == ExcelImportLog.DuplicateMode.SKIP:
                            skip_reason = f'Duplicate serial_number "{serial_no}" repeated in file.'
                        else:
                            row_errors.append(f'Duplicate serial_number "{serial_no}" within uploaded file.')
                    elif serial_key in item_by_serial:
                        existing_target = item_by_serial[serial_key]

                consumable_key = None
                if item_type == 'CONSUMABLE' and div_obj is not None and (div_obj.id, dept_code) in dept_map:
                    dept_obj = dept_map[(div_obj.id, dept_code)]
                    consumable_key = (item_name.lower(), part_no.lower(), div_obj.id, dept_obj.id)
                    if not existing_target and consumable_key in consumable_match_map:
                        existing_target = consumable_match_map[consumable_key]
                    elif not existing_target and consumable_key in seen_consumable_keys:
                        if duplicate_mode == ExcelImportLog.DuplicateMode.SKIP:
                            skip_reason = f'Duplicate consumable "{item_name}" in {div_code}/{dept_code} within file.'
                        elif duplicate_mode == ExcelImportLog.DuplicateMode.FAIL:
                            row_errors.append(f'Duplicate consumable "{item_name}" within uploaded file.')

                if existing_target is not None and not row_errors and not skip_reason:
                    # Check serial mismatch if updating by inventory_id with conflicting serial
                    if serial_no and existing_target.serial_number and existing_target.serial_number != serial_no:
                        row_errors.append(f'inventory_id "{inv_id}" already belongs to serial "{existing_target.serial_number}".')
                    elif inv_id and existing_target.inventory_id != inv_id:
                        row_errors.append(f'serial_number "{serial_no}" already belongs to "{existing_target.inventory_id}".')
                    elif duplicate_mode == ExcelImportLog.DuplicateMode.FAIL:
                        dup_label = inv_id or serial_no or item_name
                        row_errors.append(f'Duplicate record "{dup_label}" already exists ({existing_target.inventory_id}).')
                    elif duplicate_mode == ExcelImportLog.DuplicateMode.SKIP:
                        skip_reason = f'Record already exists as {existing_target.inventory_id}; skipped duplicate.'
                    else:
                        row_action = 'UPDATE'

                if not row_errors and not skip_reason:
                    # Register auto-creation previews only for clean valid rows
                    if city_name and city_name.upper() not in city_map and city_name.upper() not in pending_cities:
                        pending_cities.add(city_name.upper())
                        auto_created_preview['cities'].append(city_name)
                    if cat_code not in cat_map and cat_code not in pending_categories:
                        pending_categories.add(cat_code)
                        auto_created_preview['categories'].append(f'{cat_code} ({cat_name or cat_code})')
                    if div_obj is None and div_code not in pending_divisions:
                        pending_divisions[div_code] = set()
                        auto_created_preview['divisions'].append(f'{div_code} ({div_name or div_code})')
                    if (div_obj is None or (div_obj.id, dept_code) not in dept_map) and (div_code, dept_code) not in pending_departments:
                        pending_departments.add((div_code, dept_code))
                        auto_created_preview['departments'].append(f'{div_code}/{dept_code} ({dept_name or dept_code})')
                    if line_code and line_code not in line_map and line_code not in pending_lines:
                        pending_lines.add(line_code)
                        auto_created_preview['lines'].append(f'{line_code} ({line_name or line_code})')
                    if store_code and (div_obj is None or (div_obj.id, store_code) not in store_map) and (div_code, store_code) not in pending_stores:
                        pending_stores.add((div_code, store_code))
                        auto_created_preview['storage_locations'].append(f'{div_code}/{store_code}')

                    if inv_id:
                        seen_inv_ids.add(inv_id)
                    if serial_no:
                        seen_serials.add(serial_no.lower())
                    for sn_val in dev_serial_list:
                        seen_serials.add(sn_val.lower())
                    if consumable_key:
                        seen_consumable_keys.add(consumable_key)

                    valid_rows.append({
                        'row_num': excel_row_num,
                        'action': row_action,
                        'target_inventory_id': existing_target.inventory_id if existing_target else '',
                        'inventory_id': inv_id,
                        'item_name': item_name,
                        'item_description': _clean_cell(get_col(row_tuple, 'item_description')),
                        'category_code': cat_code,
                        'category_name': cat_name,
                        'item_type': item_type,
                        'part_number': part_no,
                        'serial_number': serial_no,
                        'master_serial_number': _clean_cell(get_col(row_tuple, 'master_serial_number')),
                        'device_serial_numbers': dev_serial_list,
                        'manufacturer': _clean_cell(get_col(row_tuple, 'manufacturer')),
                        'model_number': _clean_cell(get_col(row_tuple, 'model_number')),
                        'unit_of_measurement': _clean_cell(get_col(row_tuple, 'unit_of_measurement')) or 'Nos',
                        'quantity': qty,
                        'minimum_stock_level': min_stock,
                        'division_code': div_code,
                        'division_name': div_name,
                        'city': city_name,
                        'railway_zone': zone_name,
                        'department_code': dept_code,
                        'department_name': dept_name,
                        'line_code': line_code,
                        'line_name': line_name,
                        'station_location': _clean_cell(get_col(row_tuple, 'station_location')),
                        'storage_code': store_code,
                        'vendor_name': vendor_name,
                        'purchase_order_number': po_number,
                        'purchase_date': str(p_date) if p_date else '',
                        'warranty_expiry_date': str(w_date) if w_date else '',
                        'warranty_details': _clean_cell(get_col(row_tuple, 'warranty_details')),
                        'inventory_condition': cond,
                        'remarks': _clean_cell(get_col(row_tuple, 'remarks')),
                    })

            elif import_type == ExcelImportLog.ImportType.OUTGOING:
                inv_id = _clean_cell(get_col(row_tuple, 'inventory_id')).upper()
                rec_name = _clean_cell(get_col(row_tuple, 'recipient_name'))
                emp_id = _clean_cell(get_col(row_tuple, 'employee_id'))
                div_code = _clean_cell(get_col(row_tuple, 'division_code')).upper()
                dept_code = _clean_cell(get_col(row_tuple, 'department_code')).upper()
                purpose = _clean_cell(get_col(row_tuple, 'purpose_of_issue'))
                line_code = _clean_cell(get_col(row_tuple, 'line_code')).upper()

                if inv_id not in item_map:
                    row_errors.append(f'Unknown inventory_id "{inv_id}".')
                if not rec_name:
                    row_errors.append('recipient_name is required.')
                if not emp_id:
                    row_errors.append('employee_id is required.')
                if not purpose:
                    row_errors.append('purpose_of_issue is required.')
                if div_code not in div_map:
                    row_errors.append(f'Unknown division_code "{div_code}".')
                elif (div_map[div_code].id, dept_code) not in dept_map:
                    row_errors.append(f'department_code "{dept_code}" not in division "{div_code}".')

                try:
                    qty = _parse_int(get_col(row_tuple, 'quantity_issued'), 'quantity_issued', 1)
                except ValueError as e:
                    row_errors.append(str(e))
                    qty = 0

                if inv_id in item_map and qty > 0:
                    item_obj = item_map[inv_id]
                    if item_obj.item_type == InventoryItem.ItemType.SERIALIZED and not item_obj.has_device_serials and qty != 1:
                        row_errors.append('Serialized items must be issued in quantity 1.')
                    if qty > simulated_avail.get(inv_id, 0):
                        row_errors.append(f'Insufficient stock for {inv_id} (available: {simulated_avail.get(inv_id, 0)}).')

                try:
                    iss_date = _parse_date(get_col(row_tuple, 'issue_date'), 'issue_date') or timezone.localdate()
                    exp_date = _parse_date(get_col(row_tuple, 'expected_return_date'), 'expected_return_date')
                except ValueError as e:
                    row_errors.append(str(e))
                    iss_date, exp_date = timezone.localdate(), None

                if line_code and (line_code not in line_map or (div_code in div_map and line_map[line_code].division_id != div_map[div_code].id)):
                    row_errors.append(f'line_code "{line_code}" invalid for division "{div_code}".')

                if not row_errors:
                    simulated_avail[inv_id] -= qty
                    valid_rows.append({
                        'row_num': excel_row_num,
                        'action': 'CREATE',
                        'inventory_id': inv_id,
                        'serial_number': _clean_cell(get_col(row_tuple, 'serial_number')),
                        'quantity_issued': qty,
                        'recipient_name': rec_name,
                        'employee_id': emp_id,
                        'email': _clean_cell(get_col(row_tuple, 'email')),
                        'mobile_number': _clean_cell(get_col(row_tuple, 'mobile_number')),
                        'designation': _clean_cell(get_col(row_tuple, 'designation')),
                        'division_code': div_code,
                        'department_code': dept_code,
                        'line_code': line_code,
                        'station_location': _clean_cell(get_col(row_tuple, 'station_location')),
                        'issue_date': str(iss_date),
                        'expected_return_date': str(exp_date) if exp_date else '',
                        'purpose_of_issue': purpose,
                        'handover_remarks': _clean_cell(get_col(row_tuple, 'handover_remarks')),
                    })

            elif import_type == ExcelImportLog.ImportType.INWARD:
                inv_id = _clean_cell(get_col(row_tuple, 'inventory_id')).upper()
                item_name = _clean_cell(get_col(row_tuple, 'item_name'))
                cat_code = _clean_cell(get_col(row_tuple, 'category_code')).upper()
                cat_name = _clean_cell(get_col(row_tuple, 'category_name'))
                item_type = (_clean_cell(get_col(row_tuple, 'item_type')) or 'CONSUMABLE').upper()
                part_no = _clean_cell(get_col(row_tuple, 'part_number'))
                serial_no = _clean_cell(get_col(row_tuple, 'serial_number'))
                inw_type = _clean_cell(get_col(row_tuple, 'inward_type')).upper()
                rec_from = _clean_cell(get_col(row_tuple, 'received_from'))
                div_code = _clean_cell(get_col(row_tuple, 'receiving_division_code')).upper()
                div_name = _clean_cell(get_col(row_tuple, 'division_name'))
                city_name = _clean_cell(get_col(row_tuple, 'city'))
                dept_code = _clean_cell(get_col(row_tuple, 'department_code')).upper()
                dept_name = _clean_cell(get_col(row_tuple, 'department_name'))
                rec_loc = _clean_cell(get_col(row_tuple, 'receiving_location'))
                reason = _clean_cell(get_col(row_tuple, 'reason_for_receiving'))
                line_code = _clean_cell(get_col(row_tuple, 'line_code')).upper()

                if inw_type not in dict(InwardReceipt.InwardType.choices):
                    row_errors.append(f'Invalid inward_type "{inw_type}".')
                if not rec_from:
                    row_errors.append('received_from is required.')
                if not rec_loc:
                    row_errors.append('receiving_location is required.')
                if not reason:
                    row_errors.append('reason_for_receiving is required.')
                if not div_code:
                    row_errors.append('receiving_division_code is required.')
                if not dept_code:
                    row_errors.append('department_code is required.')

                div_obj = div_map.get(div_code)
                if div_code and div_obj is None and div_code not in pending_divisions and not auto_create_missing:
                    row_errors.append(f'Unknown receiving_division_code "{div_code}".')
                elif div_obj is not None and dept_code and (div_obj.id, dept_code) not in dept_map and (div_code, dept_code) not in pending_departments and not auto_create_missing:
                    row_errors.append(f'department_code "{dept_code}" not in division "{div_code}".')

                needs_new_item = False
                auto_item_key = f'AUTO::{item_name.lower()}::{part_no.lower()}::{div_code}::{dept_code}' if item_name else ''
                existing_consumable = None
                if not inv_id and item_type == 'CONSUMABLE' and div_obj is not None and (div_obj.id, dept_code) in dept_map:
                    existing_consumable = consumable_match_map.get(
                        (item_name.lower(), part_no.lower(), div_obj.id, dept_map[(div_obj.id, dept_code)].id)
                    )

                if inv_id and inv_id in item_map:
                    pass
                elif inv_id and inv_id in pending_items:
                    pass
                elif existing_consumable is not None:
                    inv_id = existing_consumable.inventory_id
                elif not inv_id and item_type == 'CONSUMABLE' and auto_item_key in pending_items:
                    pass
                elif serial_no and serial_no.lower() in item_by_serial:
                    inv_id = item_by_serial[serial_no.lower()].inventory_id
                else:
                    if auto_create_missing and item_name and cat_code:
                        needs_new_item = True
                        if item_type not in ('CONSUMABLE', 'SERIALIZED'):
                            row_errors.append(f'Invalid item_type "{item_type}".')
                        if item_type == 'SERIALIZED' and not serial_no:
                            row_errors.append('serial_number required to auto-create SERIALIZED item.')
                        if serial_no and (serial_no.lower() in item_by_serial or serial_no.lower() in seen_serials):
                            row_errors.append(f'serial_number "{serial_no}" already exists.')
                    else:
                        row_errors.append(
                            f'Inventory ID "{inv_id or "(blank)"}" not found. Provide item_name and category_code to auto-create it.'
                        )

                try:
                    qty = _parse_int(get_col(row_tuple, 'quantity_received'), 'quantity_received', 1)
                except ValueError as e:
                    row_errors.append(str(e))
                    qty = 0

                insp_status = (_clean_cell(get_col(row_tuple, 'inspection_status')) or 'PENDING_INSPECTION').upper()
                if insp_status not in dict(InwardReceipt.InspectionStatus.choices):
                    row_errors.append(f'Invalid inspection_status "{insp_status}".')

                acc_raw = _clean_cell(get_col(row_tuple, 'accepted_quantity'))
                acc_qty = 0
                if insp_status == 'PARTIALLY_ACCEPTED':
                    try:
                        acc_qty = _parse_int(acc_raw, 'accepted_quantity', 1)
                        if qty and acc_qty >= qty:
                            row_errors.append('accepted_quantity must be < quantity_received for PARTIALLY_ACCEPTED.')
                    except ValueError as e:
                        row_errors.append(str(e))
                elif insp_status == 'APPROVED':
                    acc_qty = qty

                try:
                    rec_date = _parse_date(get_col(row_tuple, 'received_date'), 'received_date') or timezone.localdate()
                except ValueError as e:
                    row_errors.append(str(e))
                    rec_date = timezone.localdate()

                cond = (_clean_cell(get_col(row_tuple, 'item_condition')) or 'NEW').upper()
                if cond not in dict(InventoryItem.Condition.choices):
                    row_errors.append(f'Invalid item_condition "{cond}".')

                if line_code:
                    ln_obj = line_map.get(line_code)
                    if ln_obj is not None and div_obj is not None and ln_obj.division_id != div_obj.id:
                        row_errors.append(f'line_code "{line_code}" invalid for division "{div_code}".')
                    elif ln_obj is None and line_code not in pending_lines and not auto_create_missing:
                        row_errors.append(f'Unknown line_code "{line_code}".')

                if not row_errors:
                    if city_name and city_name.upper() not in city_map and city_name.upper() not in pending_cities:
                        pending_cities.add(city_name.upper())
                        auto_created_preview['cities'].append(city_name)
                    if cat_code and cat_code not in cat_map and cat_code not in pending_categories:
                        pending_categories.add(cat_code)
                        auto_created_preview['categories'].append(f'{cat_code} ({cat_name or cat_code})')
                    if div_obj is None and div_code not in pending_divisions:
                        pending_divisions[div_code] = set()
                        auto_created_preview['divisions'].append(f'{div_code} ({div_name or div_code})')
                    if (div_obj is None or (div_obj.id, dept_code) not in dept_map) and (div_code, dept_code) not in pending_departments:
                        pending_departments.add((div_code, dept_code))
                        auto_created_preview['departments'].append(f'{div_code}/{dept_code} ({dept_name or dept_code})')
                    if line_code and line_code not in line_map and line_code not in pending_lines:
                        pending_lines.add(line_code)
                        auto_created_preview['lines'].append(line_code)
                    if needs_new_item:
                        item_label = f'{inv_id or "AUTO"} - {item_name}'
                        pending_items.add(inv_id or auto_item_key)
                        if serial_no:
                            seen_serials.add(serial_no.lower())
                        auto_created_preview['inventory_items'].append(item_label)

                    valid_rows.append({
                        'row_num': excel_row_num,
                        'action': 'CREATE',
                        'needs_new_item': needs_new_item,
                        'inventory_id': inv_id,
                        'item_name': item_name,
                        'category_code': cat_code,
                        'category_name': cat_name,
                        'item_type': item_type,
                        'part_number': part_no,
                        'serial_number': serial_no,
                        'inward_type': inw_type,
                        'quantity_received': qty,
                        'accepted_quantity': acc_qty,
                        'received_from': rec_from,
                        'source_location': _clean_cell(get_col(row_tuple, 'source_location')),
                        'supplier_vendor': _clean_cell(get_col(row_tuple, 'supplier_vendor')),
                        'purchase_order_number': _clean_cell(get_col(row_tuple, 'purchase_order_number')),
                        'invoice_number': _clean_cell(get_col(row_tuple, 'invoice_number')),
                        'receiving_division_code': div_code,
                        'division_name': div_name,
                        'city': city_name,
                        'department_code': dept_code,
                        'department_name': dept_name,
                        'line_code': line_code,
                        'receiving_location': rec_loc,
                        'received_date': str(rec_date),
                        'reason_for_receiving': reason,
                        'item_condition': cond,
                        'inspection_status': insp_status,
                        'remarks': _clean_cell(get_col(row_tuple, 'remarks')),
                    })

            elif import_type == ExcelImportLog.ImportType.RETURNS:
                inv_id = _clean_cell(get_col(row_tuple, 'inventory_id')).upper()
                ret_by = _clean_cell(get_col(row_tuple, 'returned_by_name'))
                div_code = _clean_cell(get_col(row_tuple, 'division_code')).upper()
                dept_code = _clean_cell(get_col(row_tuple, 'department_code')).upper()
                reason = _clean_cell(get_col(row_tuple, 'reason_for_return')).upper()
                ret_source = (_clean_cell(get_col(row_tuple, 'return_source')) or 'FROM_ISSUED').upper()
                out_tx_id = _clean_cell(get_col(row_tuple, 'outgoing_transaction_id')).upper()
                line_code = _clean_cell(get_col(row_tuple, 'line_code')).upper()

                if inv_id not in item_map:
                    row_errors.append(f'Unknown inventory_id "{inv_id}".')
                if not ret_by:
                    row_errors.append('returned_by_name is required.')
                if reason not in dict(ReturnedFaultyItem.ReturnReason.choices):
                    row_errors.append(f'Invalid reason_for_return "{reason}".')
                if ret_source not in dict(ReturnedFaultyItem.ReturnSource.choices):
                    row_errors.append(f'Invalid return_source "{ret_source}".')
                if div_code not in div_map:
                    row_errors.append(f'Unknown division_code "{div_code}".')
                elif (div_map[div_code].id, dept_code) not in dept_map:
                    row_errors.append(f'department_code "{dept_code}" not in division "{div_code}".')

                try:
                    qty = _parse_int(get_col(row_tuple, 'returned_quantity'), 'returned_quantity', 1)
                except ValueError as e:
                    row_errors.append(str(e))
                    qty = 0

                if inv_id in item_map and qty > 0:
                    item_obj = item_map[inv_id]
                    if out_tx_id:
                        out_meta = outgoing_map.get(out_tx_id)
                        if not out_meta or out_meta['item_id'] != item_obj.id:
                            row_errors.append(f'outgoing_transaction_id "{out_tx_id}" not found for {inv_id}.')
                        elif qty > out_meta['remaining']:
                            row_errors.append(f'Returned qty {qty} exceeds remaining qty {out_meta["remaining"]} on {out_tx_id}.')
                        else:
                            out_meta['remaining'] -= qty
                    elif ret_source == 'FROM_ISSUED' and qty > simulated_issued.get(inv_id, 0):
                        row_errors.append(f'Returned qty {qty} exceeds issued qty {simulated_issued.get(inv_id, 0)} on {inv_id}.')
                    elif ret_source == 'FROM_STORE' and qty > simulated_avail.get(inv_id, 0):
                        row_errors.append(f'Returned qty {qty} exceeds available qty {simulated_avail.get(inv_id, 0)} on {inv_id}.')

                try:
                    ret_date = _parse_date(get_col(row_tuple, 'return_date'), 'return_date') or timezone.localdate()
                except ValueError as e:
                    row_errors.append(str(e))
                    ret_date = timezone.localdate()

                cond = (_clean_cell(get_col(row_tuple, 'physical_condition')) or 'FAULTY').upper()
                if cond not in dict(InventoryItem.Condition.choices):
                    row_errors.append(f'Invalid physical_condition "{cond}".')

                if line_code and (line_code not in line_map or (div_code in div_map and line_map[line_code].division_id != div_map[div_code].id)):
                    row_errors.append(f'line_code "{line_code}" invalid for division "{div_code}".')

                if not row_errors:
                    if not out_tx_id:
                        if ret_source == 'FROM_ISSUED':
                            simulated_issued[inv_id] -= qty
                        else:
                            simulated_avail[inv_id] -= qty
                    valid_rows.append({
                        'row_num': excel_row_num,
                        'action': 'CREATE',
                        'inventory_id': inv_id,
                        'outgoing_transaction_id': out_tx_id,
                        'returned_quantity': qty,
                        'return_source': ret_source,
                        'returned_by_name': ret_by,
                        'employee_id': _clean_cell(get_col(row_tuple, 'employee_id')),
                        'email': _clean_cell(get_col(row_tuple, 'email')),
                        'division_code': div_code,
                        'department_code': dept_code,
                        'line_code': line_code,
                        'station_location': _clean_cell(get_col(row_tuple, 'station_location')),
                        'return_date': str(ret_date),
                        'reason_for_return': reason,
                        'fault_description': _clean_cell(get_col(row_tuple, 'fault_description')),
                        'physical_condition': cond,
                        'final_remarks': _clean_cell(get_col(row_tuple, 'final_remarks')),
                    })
        except Exception as exc:
            row_errors.append(f'Unexpected parse error: {exc}')

        if skip_reason:
            skipped_rows.append({
                'row_num': excel_row_num,
                'reason': skip_reason,
                'raw': raw_dict,
            })
        elif row_errors:
            error_rows.append({
                'row_num': excel_row_num,
                'errors': row_errors,
                'raw': raw_dict,
            })

    create_preview_count = sum(1 for r in valid_rows if r.get('action', 'CREATE') == 'CREATE')
    update_preview_count = sum(1 for r in valid_rows if r.get('action') == 'UPDATE')

    has_actionable = bool(valid_rows)
    batch_status = ExcelImportLog.Status.PREVIEW if has_actionable else (
        ExcelImportLog.Status.COMPLETED if skipped_rows and not error_rows else ExcelImportLog.Status.FAILED
    )

    batch = ExcelImportLog.objects.create(
        import_type=import_type,
        file_name=file_name,
        uploaded_by=user,
        auto_create_missing=auto_create_missing,
        duplicate_mode=duplicate_mode,
        total_rows=len(df),
        created_rows=0,
        updated_rows=0,
        skipped_rows=len(skipped_rows),
        failed_rows=len(error_rows),
        imported_rows=0,
        rejected_rows=len(error_rows),
        auto_created_summary=auto_created_preview,
        error_summary='\n'.join(f"Row {e['row_num']}: {'; '.join(e['errors'])}" for e in error_rows[:50]),
        status=batch_status,
        completed_at=timezone.now() if batch_status != ExcelImportLog.Status.PREVIEW else None,
    )

    staging_data = {
        'import_type': import_type,
        'valid_rows': valid_rows,
        'skipped_rows': skipped_rows,
        'error_rows': error_rows,
        'auto_created_preview': auto_created_preview,
    }
    _staging_path(batch.batch_id).write_text(json.dumps(staging_data), encoding='utf-8')

    return {
        'batch': batch,
        'valid_rows': valid_rows,
        'create_count': create_preview_count,
        'update_count': update_preview_count,
        'skipped_rows': skipped_rows,
        'error_rows': error_rows,
        'auto_created_preview': auto_created_preview,
        'columns': schema['columns'],
    }


def _resolve_or_create_masters(
    *,
    city_name: str,
    cat_code: str,
    cat_name: str,
    div_code: str,
    div_name: str,
    zone_name: str,
    dept_code: str,
    dept_name: str,
    line_code: str,
    line_name: str,
    store_code: str,
    station_location: str,
    city_map: dict,
    cat_map: dict,
    div_map: dict,
    dept_map: dict,
    line_map: dict,
    store_map: dict,
    created_log: dict,
):
    city_obj = None
    if city_name:
        key = city_name.strip().upper()
        city_obj = city_map.get(key)
        if city_obj is None:
            city_obj = City.objects.filter(name__iexact=city_name.strip()).first()
            if city_obj is None:
                city_obj = City.objects.create(name=city_name.strip())
                created_log['cities'].append(city_obj.name)
            city_map[key] = city_obj

    cat_obj = None
    if cat_code:
        cat_obj = cat_map.get(cat_code)
        if cat_obj is None:
            resolved_name = (cat_name or cat_code).strip()
            cat_obj = ItemCategory.objects.filter(
                Q(code__iexact=cat_code) | Q(name__iexact=resolved_name)
            ).first()
            if cat_obj is None:
                cat_obj = ItemCategory.objects.create(
                    code=cat_code,
                    name=resolved_name,
                    description='Auto-created during Excel import',
                )
                created_log['categories'].append(str(cat_obj))
            cat_map[cat_code] = cat_obj

    div_obj = div_map.get(div_code)
    if div_obj is None:
        div_obj = Division.objects.create(
            division_code=div_code,
            division_name=div_name or div_code,
            railway_zone=zone_name or 'MPLS NOC Zone',
            city=city_obj,
            location=city_obj.name if city_obj else 'Regional NOC Hub',
            in_charge='Assigned via Import',
        )
        div_map[div_code] = div_obj
        created_log['divisions'].append(str(div_obj))
    elif city_obj and not div_obj.city_id:
        div_obj.city = city_obj
        div_obj.save(update_fields=['city', 'updated_at'])

    dept_obj = dept_map.get((div_obj.id, dept_code))
    if dept_obj is None:
        dept_obj = Department.objects.create(
            division=div_obj,
            department_code=dept_code,
            department_name=dept_name or dept_code,
            in_charge='Assigned via Import',
        )
        dept_map[(div_obj.id, dept_code)] = dept_obj
        created_log['departments'].append(str(dept_obj))

    line_obj = None
    if line_code:
        line_obj = line_map.get(line_code)
        if line_obj is None:
            line_obj = RailwayLine.objects.create(
                division=div_obj,
                department=dept_obj,
                line_code=line_code,
                line_name=line_name or line_code,
                station_location=station_location or div_obj.location,
            )
            line_map[line_code] = line_obj
            created_log['lines'].append(str(line_obj))

    store_obj = None
    if store_code:
        store_obj = store_map.get((div_obj.id, store_code))
        if store_obj is None:
            store_obj = StorageLocation.objects.create(
                division=div_obj,
                department=dept_obj,
                railway_line=line_obj,
                code=store_code,
                name=store_code,
                station_name=station_location or div_obj.location,
            )
            store_map[(div_obj.id, store_code)] = store_obj
            created_log['storage_locations'].append(str(store_obj))

    return city_obj, cat_obj, div_obj, dept_obj, line_obj, store_obj


@transaction.atomic
def commit_staged_import(batch_id: str, user, request=None) -> ExcelImportLog:
    batch = ExcelImportLog.objects.select_for_update().get(batch_id=batch_id)
    if batch.status != ExcelImportLog.Status.PREVIEW:
        raise ValidationError('This import batch is not pending confirmation.')

    staging_file = _staging_path(batch.batch_id)
    if not staging_file.exists():
        raise ValidationError('Staged preview data expired or missing; please re-upload the file.')

    payload = json.loads(staging_file.read_text(encoding='utf-8'))
    valid_rows = payload.get('valid_rows', [])
    if not valid_rows:
        raise ValidationError('No valid rows exist in this batch to import.')

    city_map = {c.name.strip().upper(): c for c in City.objects.all()}
    div_map = {d.division_code.strip().upper(): d for d in Division.objects.all()}
    cat_map = {c.code.strip().upper(): c for c in ItemCategory.objects.all()}
    dept_map = {(d.division_id, d.department_code.strip().upper()): d for d in Department.objects.all()}
    line_map = {ln.line_code.strip().upper(): ln for ln in RailwayLine.objects.all()}
    store_map = {(s.division_id, s.code.strip().upper()): s for s in StorageLocation.objects.all()}

    created_masters = {
        'cities': [],
        'categories': [],
        'divisions': [],
        'departments': [],
        'lines': [],
        'storage_locations': [],
        'inventory_items': [],
    }

    created_count = 0
    updated_count = 0
    auto_created_consumables = {}

    for row in valid_rows:
        if batch.import_type == ExcelImportLog.ImportType.INVENTORY_MASTER:
            _, cat_obj, div_obj, dept_obj, line_obj, store_obj = _resolve_or_create_masters(
                city_name=row.get('city', ''),
                cat_code=row['category_code'],
                cat_name=row.get('category_name', ''),
                div_code=row['division_code'],
                div_name=row.get('division_name', ''),
                zone_name=row.get('railway_zone', ''),
                dept_code=row['department_code'],
                dept_name=row.get('department_name', ''),
                line_code=row.get('line_code', ''),
                line_name=row.get('line_name', ''),
                store_code=row.get('storage_code', ''),
                station_location=row.get('station_location', ''),
                city_map=city_map,
                cat_map=cat_map,
                div_map=div_map,
                dept_map=dept_map,
                line_map=line_map,
                store_map=store_map,
                created_log=created_masters,
            )

            if row.get('action') == 'UPDATE' and row.get('target_inventory_id'):
                item_obj = InventoryItem.objects.select_for_update().filter(
                    inventory_id=row['target_inventory_id']
                ).first()
                if item_obj is None:
                    raise ValidationError(
                        f"Target inventory item '{row['target_inventory_id']}' no longer exists; please re-upload and preview."
                    )
                before = _snapshot_buckets(item_obj)
                if row.get('manufacturer'):
                    item_obj.manufacturer = row['manufacturer']
                if row.get('model_number'):
                    item_obj.model_number = row['model_number']
                if row.get('item_description'):
                    item_obj.item_description = row['item_description']
                if row.get('station_location'):
                    item_obj.station_location = row['station_location']
                if row.get('vendor_name'):
                    item_obj.vendor_name = row['vendor_name']
                if row.get('purchase_order_number'):
                    item_obj.purchase_order_number = row['purchase_order_number']
                if row.get('master_serial_number'):
                    item_obj.master_serial_number = row['master_serial_number']
                if row.get('warranty_details'):
                    item_obj.warranty_details = row['warranty_details']
                if store_obj and store_obj.division_id == item_obj.division_id:
                    item_obj.storage_location = store_obj
                if line_obj and line_obj.division_id == item_obj.division_id:
                    item_obj.railway_line = line_obj
                if row.get('remarks'):
                    item_obj.remarks = row['remarks']

                delta = 0
                if item_obj.item_type == InventoryItem.ItemType.CONSUMABLE and row['quantity'] > 0:
                    item_obj.available_quantity += row['quantity']
                    delta = row['quantity']

                item_obj.save()
                if delta != 0:
                    _create_ledger_entry(
                        item=item_obj,
                        before=before,
                        transaction_type=StockLedger.TransactionType.EXCEL_IMPORT,
                        reference_id=batch.batch_id,
                        quantity_changed=delta,
                        division=item_obj.division,
                        user=user,
                        remarks=f'Stock updated via Excel batch {batch.batch_id}',
                    )
                log_activity(
                    user=user,
                    action=ActivityLog.Action.UPDATE,
                    module='Excel Import',
                    inventory_id=item_obj.inventory_id,
                    transaction_id=batch.batch_id,
                    previous_value={'available': before['available']},
                    updated_value={'available': item_obj.available_quantity},
                    remarks=f'Updated existing record via Excel batch {batch.batch_id}',
                    request=request,
                )
                updated_count += 1
            else:
                item = InventoryItem(
                    inventory_id=row['inventory_id'],
                    item_name=row['item_name'],
                    item_description=row['item_description'],
                    category=cat_obj,
                    item_type=row['item_type'],
                    part_number=row['part_number'],
                    serial_number=row['serial_number'] or None,
                    master_serial_number=row.get('master_serial_number', ''),
                    manufacturer=row['manufacturer'],
                    model_number=row['model_number'],
                    unit_of_measurement=row['unit_of_measurement'],
                    minimum_stock_level=row['minimum_stock_level'],
                    division=div_obj,
                    railway_zone=row.get('railway_zone') or div_obj.railway_zone,
                    department=dept_obj,
                    railway_line=line_obj,
                    station_location=row['station_location'],
                    storage_location=store_obj,
                    vendor_name=row.get('vendor_name', ''),
                    purchase_order_number=row.get('purchase_order_number', ''),
                    purchase_date=date.fromisoformat(row['purchase_date']) if row.get('purchase_date') else None,
                    warranty_expiry_date=date.fromisoformat(row['warranty_expiry_date']) if row.get('warranty_expiry_date') else None,
                    warranty_details=row.get('warranty_details', ''),
                    inventory_condition=row['inventory_condition'],
                    remarks=row['remarks'],
                )
                create_inventory_item_with_stock(
                    item,
                    initial_quantity=row['quantity'],
                    user=user,
                    request=request,
                    ledger_type=StockLedger.TransactionType.EXCEL_IMPORT,
                    remarks=f'Imported via Excel batch {batch.batch_id}',
                )
                dev_serials = row.get('device_serial_numbers') or []
                if dev_serials:
                    save_device_serial_numbers(item.pk, dev_serials, user=user, request=request)
                created_count += 1

        elif batch.import_type == ExcelImportLog.ImportType.OUTGOING:
            item_obj = InventoryItem.objects.get(inventory_id=row['inventory_id'])
            div_obj = div_map[row['division_code']]
            dept_obj = dept_map[(div_obj.id, row['department_code'])]
            line_obj = line_map.get(row['line_code']) if row.get('line_code') else None
            issue = OutgoingIssue(
                inventory_item=item_obj,
                serial_number=row.get('serial_number', ''),
                quantity_issued=row['quantity_issued'],
                recipient_name=row['recipient_name'],
                employee_id=row['employee_id'],
                email=row['email'],
                mobile_number=row['mobile_number'],
                designation=row['designation'],
                division=div_obj,
                department=dept_obj,
                railway_line=line_obj,
                station_location=row['station_location'],
                issue_date=date.fromisoformat(row['issue_date']),
                expected_return_date=date.fromisoformat(row['expected_return_date']) if row.get('expected_return_date') else None,
                purpose_of_issue=row['purpose_of_issue'],
                handover_remarks=row['handover_remarks'],
                status=OutgoingIssue.Status.ISSUED,
            )
            issue_outgoing_inventory(issue, user=user, request=request)
            created_count += 1

        elif batch.import_type == ExcelImportLog.ImportType.INWARD:
            _, cat_obj, div_obj, dept_obj, line_obj, _ = _resolve_or_create_masters(
                city_name=row.get('city', ''),
                cat_code=row.get('category_code', ''),
                cat_name=row.get('category_name', ''),
                div_code=row['receiving_division_code'],
                div_name=row.get('division_name', ''),
                zone_name='',
                dept_code=row['department_code'],
                dept_name=row.get('department_name', ''),
                line_code=row.get('line_code', ''),
                line_name='',
                store_code='',
                station_location=row.get('receiving_location', ''),
                city_map=city_map,
                cat_map=cat_map,
                div_map=div_map,
                dept_map=dept_map,
                line_map=line_map,
                store_map=store_map,
                created_log=created_masters,
            )
            item_obj = None
            if row.get('inventory_id'):
                item_obj = InventoryItem.objects.filter(inventory_id=row['inventory_id']).first()
            if item_obj is None and row.get('item_type', 'CONSUMABLE') == 'CONSUMABLE':
                auto_key = (
                    row.get('item_name', '').strip().lower(),
                    row.get('part_number', '').strip().lower(),
                    div_obj.id,
                    dept_obj.id,
                )
                item_obj = auto_created_consumables.get(auto_key) or InventoryItem.objects.filter(
                    item_type=InventoryItem.ItemType.CONSUMABLE,
                    item_name__iexact=row.get('item_name', '').strip(),
                    part_number__iexact=row.get('part_number', '').strip(),
                    division=div_obj,
                    department=dept_obj,
                ).first()
            if item_obj is None and row.get('needs_new_item'):
                item_obj = InventoryItem(
                    inventory_id=row.get('inventory_id', ''),
                    item_name=row['item_name'],
                    category=cat_obj,
                    item_type=row.get('item_type', InventoryItem.ItemType.CONSUMABLE),
                    part_number=row.get('part_number', ''),
                    serial_number=row.get('serial_number') or None,
                    division=div_obj,
                    department=dept_obj,
                    railway_line=line_obj,
                    station_location=row.get('receiving_location', ''),
                    minimum_stock_level=0 if row.get('item_type') == 'SERIALIZED' else 5,
                    inventory_condition=row.get('item_condition', InventoryItem.Condition.NEW),
                    remarks=f'Auto-created during Inward Excel batch {batch.batch_id}',
                )
                create_inventory_item_with_stock(
                    item_obj,
                    initial_quantity=0,
                    user=user,
                    request=request,
                    ledger_type=StockLedger.TransactionType.EXCEL_IMPORT,
                    remarks=f'Auto-created item from Inward batch {batch.batch_id}',
                )
                if item_obj.item_type == InventoryItem.ItemType.CONSUMABLE:
                    auto_created_consumables[(
                        item_obj.item_name.strip().lower(),
                        (item_obj.part_number or '').strip().lower(),
                        div_obj.id,
                        dept_obj.id,
                    )] = item_obj
                created_masters['inventory_items'].append(f'{item_obj.inventory_id} - {item_obj.item_name}')

            receipt = InwardReceipt(
                inventory_item=item_obj,
                item_category=item_obj.category,
                inward_type=row['inward_type'],
                quantity_received=row['quantity_received'],
                accepted_quantity=row['accepted_quantity'],
                received_from=row['received_from'],
                source_location=row['source_location'],
                supplier_vendor=row['supplier_vendor'],
                purchase_order_number=row['purchase_order_number'],
                invoice_number=row['invoice_number'],
                receiving_division=div_obj,
                department=dept_obj,
                railway_line=line_obj,
                receiving_location=row['receiving_location'],
                received_date=date.fromisoformat(row['received_date']),
                reason_for_receiving=row['reason_for_receiving'],
                item_condition=row['item_condition'],
                inspection_status=row['inspection_status'],
                remarks=row['remarks'],
            )
            record_inward_receipt(receipt, user=user, request=request, allow_direct_post=True)
            created_count += 1

        elif batch.import_type == ExcelImportLog.ImportType.RETURNS:
            item_obj = InventoryItem.objects.get(inventory_id=row['inventory_id'])
            div_obj = div_map[row['division_code']]
            dept_obj = dept_map[(div_obj.id, row['department_code'])]
            line_obj = line_map.get(row['line_code']) if row.get('line_code') else None
            out_obj = None
            if row.get('outgoing_transaction_id'):
                out_obj = OutgoingIssue.objects.filter(transaction_id=row['outgoing_transaction_id']).first()
            ret = ReturnedFaultyItem(
                inventory_item=item_obj,
                outgoing_issue=out_obj,
                returned_quantity=row['returned_quantity'],
                return_source=row['return_source'],
                returned_by_name=row['returned_by_name'],
                employee_id=row['employee_id'],
                email=row['email'],
                division=div_obj,
                department=dept_obj,
                railway_line=line_obj,
                station_location=row['station_location'],
                return_date=date.fromisoformat(row['return_date']),
                reason_for_return=row['reason_for_return'],
                fault_description=row['fault_description'],
                physical_condition=row['physical_condition'],
                final_remarks=row['final_remarks'],
            )
            record_return_and_faulty(ret, user=user, request=request)
            created_count += 1

    batch.created_rows = created_count
    batch.updated_rows = updated_count
    batch.imported_rows = created_count + updated_count
    batch.auto_created_summary = created_masters
    batch.status = (
        ExcelImportLog.Status.PARTIAL
        if (batch.failed_rows > 0 or batch.skipped_rows > 0)
        else ExcelImportLog.Status.COMPLETED
    )
    batch.completed_at = timezone.now()
    batch.save()

    staging_file.unlink(missing_ok=True)
    invalidate_dashboard_cache()

    log_activity(
        user=user,
        action=ActivityLog.Action.EXCEL_IMPORT,
        module='Excel Import',
        transaction_id=batch.batch_id,
        updated_value={
            'total_rows': batch.total_rows,
            'created_rows': batch.created_rows,
            'updated_rows': batch.updated_rows,
            'skipped_rows': batch.skipped_rows,
            'failed_rows': batch.failed_rows,
            'auto_created_masters': created_masters,
            'file': batch.file_name,
        },
        remarks=(
            f'Processed {batch.total_rows}: {created_count} created, {updated_count} updated, '
            f'{batch.skipped_rows} skipped, {batch.failed_rows} failed ({batch.file_name})'
        ),
        request=request,
    )
    return batch


def cancel_staged_import(batch_id: str, user, request=None) -> ExcelImportLog:
    batch = ExcelImportLog.objects.filter(batch_id=batch_id).first()
    if batch is None:
        raise ValidationError(f'Import batch "{batch_id}" not found.')
    if batch.status == ExcelImportLog.Status.PREVIEW:
        batch.status = ExcelImportLog.Status.CANCELLED
        batch.completed_at = timezone.now()
        batch.save()
        _staging_path(batch.batch_id).unlink(missing_ok=True)
        log_activity(
            user=user,
            action=ActivityLog.Action.CANCEL,
            module='Excel Import',
            transaction_id=batch.batch_id,
            remarks=f'Cancelled Excel import batch {batch.batch_id} ({batch.file_name})',
            request=request,
        )
    return batch


def build_import_report_bytes(batch: ExcelImportLog) -> bytes:
    """Builds an Excel report summarizing batch stats, auto-created masters, skipped duplicates, and row errors."""
    wb = Workbook()
    ws = wb.active
    ws.title = 'Import Summary'

    ws.append(['MPLS NOC IMS - Excel Import Result Report'])
    ws.append(['Batch ID', batch.batch_id])
    ws.append(['Import Type', batch.get_import_type_display()])
    ws.append(['File Name', batch.file_name])
    ws.append(['Status', batch.get_status_display()])
    ws.append(['Total Processed', batch.total_rows])
    ws.append(['Created', batch.created_rows])
    ws.append(['Updated', batch.updated_rows])
    ws.append(['Skipped (Duplicates)', batch.skipped_rows])
    ws.append(['Failed (Errors)', batch.failed_rows])

    staging = _staging_path(batch.batch_id)
    if staging.exists():
        data = json.loads(staging.read_text(encoding='utf-8'))
        errs = data.get('error_rows', [])
        skips = data.get('skipped_rows', [])
        if errs:
            ws_err = wb.create_sheet('Row Errors')
            ws_err.append(['Excel Row #', 'Errors', 'Raw Data'])
            for e in errs:
                ws_err.append([e['row_num'], '; '.join(e['errors']), json.dumps(e.get('raw', {}))])
        if skips:
            ws_skip = wb.create_sheet('Skipped Duplicates')
            ws_skip.append(['Excel Row #', 'Reason', 'Raw Data'])
            for s in skips:
                ws_skip.append([s['row_num'], s['reason'], json.dumps(s.get('raw', {}))])
    elif batch.error_summary:
        ws_err = wb.create_sheet('Row Errors')
        ws_err.append(['Error Summary'])
        for line in batch.error_summary.splitlines():
            ws_err.append([line])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
