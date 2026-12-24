import json
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required
from audit.models import ActivityLog
from audit.services import log_activity
from departments.models import Department
from divisions.models import Division
from inventory.models import InventoryItem, ItemCategory
from inventory.utils import get_page_size, get_safe_next_url
from reports.models import GeneratedReport
from reports.services import build_report_dataset, render_workbook_bytes
from .models import ExcelImportLog
from .services import (
    TEMPLATE_DEFINITIONS,
    _staging_path,
    build_import_report_bytes,
    build_template_bytes,
    cancel_staged_import,
    commit_staged_import,
    parse_and_validate_excel,
)


EXPORT_MAP = {
    'inventory_master': GeneratedReport.ReportType.COMPLETE_INVENTORY,
    'available': GeneratedReport.ReportType.AVAILABLE_STOCK,
    'outgoing': GeneratedReport.ReportType.OUTGOING_INVENTORY,
    'inward': GeneratedReport.ReportType.INWARD_INVENTORY,
    'returned': GeneratedReport.ReportType.RETURNED_INVENTORY,
    'faulty': GeneratedReport.ReportType.FAULTY_INVENTORY,
    'division_wise': GeneratedReport.ReportType.DIVISION_WISE,
    'department_wise': GeneratedReport.ReportType.DEPARTMENT_WISE,
    'line_wise': GeneratedReport.ReportType.LINE_WISE,
    'transfers': GeneratedReport.ReportType.TRANSFER_REPORT,
    'low_stock': GeneratedReport.ReportType.LOW_STOCK,
    'employee_wise': GeneratedReport.ReportType.EMPLOYEE_WISE,
}


@admin_required
def import_hub(request):
    if request.method == 'POST':
        import_type = request.POST.get('import_type', ExcelImportLog.ImportType.INVENTORY_MASTER)
        uploaded_file = request.FILES.get('excel_file')
        auto_create_missing = request.POST.get('auto_create_missing') == '1'
        duplicate_mode = request.POST.get('duplicate_mode', ExcelImportLog.DuplicateMode.SKIP)
        if duplicate_mode not in ExcelImportLog.DuplicateMode.values:
            duplicate_mode = ExcelImportLog.DuplicateMode.SKIP

        if import_type not in TEMPLATE_DEFINITIONS:
            messages.error(request, 'Invalid import type selected.')
            return redirect('imports_exports:import_hub')
        if not uploaded_file:
            messages.error(request, 'Please select an .xlsx, .xls, or .csv file to upload.')
            return redirect('imports_exports:import_hub')
        try:
            preview = parse_and_validate_excel(
                uploaded_file,
                import_type,
                request.user,
                auto_create_missing=auto_create_missing,
                duplicate_mode=duplicate_mode,
            )
            return redirect('imports_exports:import_preview', batch_id=preview['batch'].batch_id)
        except ValidationError as exc:
            messages.error(request, '; '.join(exc.messages))
            return redirect('imports_exports:import_hub')

    logs_qs = ExcelImportLog.objects.select_related('uploaded_by').all()
    paginator = Paginator(logs_qs, get_page_size(25))
    page_obj = paginator.get_page(request.GET.get('page'))
    schema_guide = {
        k: {
            'label': v['label'],
            'required': [c.replace('division', 'territory') for c in v['required']],
            'columns': v.get('display_columns') or v['columns'],
        }
        for k, v in TEMPLATE_DEFINITIONS.items()
    }
    return render(request, 'imports_exports/import_hub.html', {
        'import_types': ExcelImportLog.ImportType.choices,
        'duplicate_modes': ExcelImportLog.DuplicateMode.choices,
        'schema_guide': schema_guide,
        'export_datasets': [
            ('inventory_master', 'Complete Inventory Master'),
            ('available', 'Available Inventory'),
            ('outgoing', 'Outgoing Inventory'),
            ('inward', 'Received Inventory'),
            ('returned', 'Returned Inventory'),
            ('faulty', 'Faulty Inventory'),
            ('division_wise', 'Territory-Wise Inventory'),
            ('department_wise', 'Department-Wise Inventory'),
            ('line_wise', 'Line-Wise Inventory'),
            ('transfers', 'Transfer History'),
            ('low_stock', 'Low Stock Report'),
            ('employee_wise', 'Employee-Wise Issued Inventory'),
        ],
        'divisions': Division.objects.filter(is_active=True),
        'departments': Department.objects.filter(is_active=True),
        'categories': ItemCategory.objects.filter(is_active=True),
        'status_choices': InventoryItem.Status.choices,
        'logs': page_obj,
        'page_obj': page_obj,
    })


@admin_required
def import_preview(request, batch_id):
    batch = get_object_or_404(ExcelImportLog, batch_id=batch_id)
    staging = _staging_path(batch.batch_id)
    valid_rows = []
    skipped_rows = []
    error_rows = []
    auto_created_preview = batch.auto_created_summary or {}
    columns = TEMPLATE_DEFINITIONS[batch.import_type]['columns']
    if staging.exists():
        data = json.loads(staging.read_text(encoding='utf-8'))
        valid_rows = data.get('valid_rows', [])
        skipped_rows = data.get('skipped_rows', [])
        error_rows = data.get('error_rows', [])
        auto_created_preview = data.get('auto_created_preview', auto_created_preview)

    create_count = sum(1 for r in valid_rows if r.get('action', 'CREATE') == 'CREATE')
    update_count = sum(1 for r in valid_rows if r.get('action') == 'UPDATE')

    hidden_keys = {'row_num', 'action', 'needs_new_item', 'target_inventory_id'}
    preview_keys = []
    if valid_rows:
        preview_keys = [k for k in valid_rows[0].keys() if k not in hidden_keys]
    preview_headers = [
        (k, k.replace('division', 'territory').replace('railway_zone', 'section').replace('_', ' ').title())
        for k in preview_keys
    ]
    preview_table_rows = [
        {
            'row_num': r['row_num'],
            'action': r.get('action', 'CREATE'),
            'cells': [
                (', '.join(r[k]) if isinstance(r.get(k), list) else r.get(k, ''))
                for k in preview_keys
            ],
        }
        for r in valid_rows[:100]
    ]

    return render(request, 'imports_exports/import_preview.html', {
        'batch': batch,
        'valid_rows': valid_rows,
        'preview_headers': preview_headers,
        'preview_table_rows': preview_table_rows,
        'valid_rows_count': len(valid_rows),
        'error_rows_count': len(error_rows),
        'skipped_rows_count': len(skipped_rows),
        'create_count': create_count,
        'update_count': update_count,
        'skipped_rows': skipped_rows[:200],
        'error_rows': error_rows[:200],
        'auto_created_preview': auto_created_preview,
        'columns': columns,
    })


@admin_required
@require_POST
def import_confirm(request, batch_id):
    try:
        batch = commit_staged_import(batch_id, user=request.user, request=request)
        messages.success(
            request,
            f'Import {batch.batch_id} finished — Processed: {batch.total_rows}, '
            f'Created: {batch.created_rows}, Updated: {batch.updated_rows}, '
            f'Skipped: {batch.skipped_rows}, Failed: {batch.failed_rows}.',
        )
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('imports_exports:import_preview', batch_id=batch_id)


@admin_required
@require_POST
def import_cancel(request, batch_id):
    try:
        cancel_staged_import(batch_id, user=request.user, request=request)
        messages.info(request, f'Import batch {batch_id} cancelled. No records were imported.')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('imports_exports:import_hub')


@admin_required
@require_POST
def import_delete(request, batch_id):
    batch = get_object_or_404(ExcelImportLog, batch_id=batch_id)
    file_name = batch.file_name
    status_val = batch.status
    next_url = get_safe_next_url(request)
    staging = _staging_path(batch.batch_id)
    if staging.exists():
        staging.unlink()
    batch.delete()
    log_activity(
        user=request.user,
        action=ActivityLog.Action.CANCEL,
        module='Excel Import',
        transaction_id=batch_id,
        previous_value={'file_name': file_name, 'status': status_val},
        remarks=f'Deleted Excel import log {batch_id} ({file_name})',
        request=request,
    )
    messages.success(request, f'Import log {batch_id} deleted.')
    return redirect(next_url or 'imports_exports:import_hub')


@admin_required
def import_report_download(request, batch_id):
    batch = get_object_or_404(ExcelImportLog, batch_id=batch_id)
    content = build_import_report_bytes(batch)
    resp = HttpResponse(
        content,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="{batch.batch_id}_import_report.xlsx"'
    return resp


@admin_required
def download_template(request, import_type):
    if import_type not in TEMPLATE_DEFINITIONS:
        raise Http404('Unknown template type.')
    content = build_template_bytes(import_type)
    resp = HttpResponse(
        content,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="{import_type.lower()}_template.xlsx"'
    return resp


@admin_required
def export_excel(request, dataset):
    report_type = EXPORT_MAP.get(dataset)
    if not report_type:
        raise Http404('Unknown export dataset.')

    filters = {
        'division': request.GET.get('division', '').strip(),
        'department': request.GET.get('department', '').strip(),
        'railway_line': request.GET.get('railway_line', '').strip(),
        'category': request.GET.get('category', '').strip(),
        'start_date': request.GET.get('start_date', '').strip(),
        'end_date': request.GET.get('end_date', '').strip(),
        'status': request.GET.get('status', '').strip(),
        'repair_status': request.GET.get('repair_status', '').strip(),
        'bucket': request.GET.get('bucket', '').strip(),
        'faulty_only': request.GET.get('faulty_only', '').strip(),
        'has_available': request.GET.get('has_available', '').strip(),
        'has_issued': request.GET.get('has_issued', '').strip(),
        'low_stock': request.GET.get('low_stock', '').strip(),
        'faulty_repair': request.GET.get('faulty_repair', '').strip(),
        'pending': request.GET.get('pending', '').strip(),
        'accepted_only': request.GET.get('accepted_only', '').strip(),
    }
    title, columns, rows = build_report_dataset(report_type, filters)
    content = render_workbook_bytes(title, columns, rows, subtitle=f'Exported by {request.user.username}')

    log_activity(
        user=request.user,
        action=ActivityLog.Action.EXCEL_EXPORT,
        module='Excel Export',
        transaction_id=dataset.upper(),
        remarks=f'Exported {dataset} ({len(rows)} rows)',
        request=request,
    )

    resp = HttpResponse(
        content,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="{dataset}_export.xlsx"'
    return resp
