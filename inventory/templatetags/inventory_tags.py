import os
from django import template
from django.utils.html import format_html
from inventory.utils import issue_submission_token

register = template.Library()

STATUS_STYLES = {
    'AVAILABLE': ('bg-success-subtle text-success border-success-subtle', 'Available'),
    'ISSUED': ('bg-primary-subtle text-primary border-primary-subtle', 'Issued'),
    'IN_USE': ('bg-primary-subtle text-primary border-primary-subtle', 'In Use'),
    'LOW_STOCK': ('bg-warning-subtle text-warning-emphasis border-warning-subtle', 'Low Stock'),
    'OUT_OF_STOCK': ('bg-secondary-subtle text-secondary border-secondary-subtle', 'Out of Stock'),
    'RETURNED_INSPECTION': ('bg-info-subtle text-info-emphasis border-info-subtle', 'Returned (Inspection)'),
    'PENDING_INSPECTION': ('bg-info-subtle text-info-emphasis border-info-subtle', 'Pending Inspection'),
    'PENDING_APPROVAL': ('bg-warning-subtle text-warning-emphasis border-warning-subtle', 'Pending Approval'),
    'APPROVED': ('bg-success-subtle text-success border-success-subtle', 'Approved'),
    'RECEIVED': ('bg-success-subtle text-success border-success-subtle', 'Received'),
    'PARTIALLY_ACCEPTED': ('bg-warning-subtle text-warning-emphasis border-warning-subtle', 'Partially Accepted'),
    'PARTIALLY_RETURNED': ('bg-info-subtle text-info-emphasis border-info-subtle', 'Partially Returned'),
    'FULLY_RETURNED': ('bg-success-subtle text-success border-success-subtle', 'Fully Returned'),
    'OVERDUE': ('bg-danger-subtle text-danger border-danger-subtle', 'Overdue'),
    'FAULTY': ('bg-danger-subtle text-danger border-danger-subtle', 'Faulty'),
    'CONFIRMED_FAULTY': ('bg-danger-subtle text-danger border-danger-subtle', 'Faulty (Confirmed)'),
    'UNDER_REPAIR': ('bg-warning-subtle text-warning-emphasis border-warning-subtle', 'Under Repair'),
    'SENT_TO_VENDOR': ('bg-warning-subtle text-warning-emphasis border-warning-subtle', 'Sent to Vendor'),
    'REPAIR_COMPLETED': ('bg-info-subtle text-info-emphasis border-info-subtle', 'Repair Completed'),
    'READY_FOR_REUSE': ('bg-success-subtle text-success border-success-subtle', 'Ready for Reuse'),
    'BEYOND_REPAIR': ('bg-danger text-white', 'Beyond Repair'),
    'SCRAPPED': ('bg-dark text-white', 'Scrapped'),
    'DISPATCHED': ('bg-primary-subtle text-primary border-primary-subtle', 'Dispatched'),
    'IN_TRANSIT': ('bg-warning-subtle text-warning-emphasis border-warning-subtle', 'In Transit'),
    'REJECTED': ('bg-danger-subtle text-danger border-danger-subtle', 'Rejected'),
    'CANCELLED': ('bg-secondary-subtle text-secondary border-secondary-subtle', 'Cancelled'),
}


@register.simple_tag
def status_badge(status_code, custom_label=None):
    css_cls, default_label = STATUS_STYLES.get(
        status_code,
        ('bg-light text-dark border', str(status_code)),
    )
    label = custom_label or default_label
    return format_html('<span class="badge border badge-status {}">{}</span>', css_cls, label)


@register.simple_tag
def get_elided_page_range(page_obj):
    """Return compact elided page numbers safe for 10-lakh+ record paginators."""
    return page_obj.paginator.get_elided_page_range(page_obj.number, on_each_side=2, on_ends=1)


@register.simple_tag(takes_context=True)
def submission_token(context):
    """Render a hidden single-use submission token input to prevent double-submit stock mutations."""
    request = context.get('request')
    uid = getattr(getattr(request, 'user', None), 'pk', None)
    token = issue_submission_token(uid)
    return format_html('<input type="hidden" name="_submission_token" value="{}">', token)


def _format_file_size(num_bytes: int | None) -> str:
    if not num_bytes:
        return ''
    if num_bytes < 1024:
        return f'{num_bytes} B'
    if num_bytes < 1024 * 1024:
        return f'{num_bytes / 1024:.1f} KB'
    return f'{num_bytes / (1024 * 1024):.2f} MB'


@register.inclusion_tag('includes/document_viewer.html')
def render_document_card(
    file_field,
    title='Document',
    empty_message=None,
    uploaded_by=None,
    uploaded_at=None,
    viewer_id=None,
):
    """Render a safe preview & open-in-browser panel for PDF/JPG/JPEG FileFields."""
    has_ref = bool(file_field and getattr(file_field, 'name', ''))
    file_exists = False
    file_url = ''
    file_name = ''
    file_size = ''
    is_pdf = False
    is_image = False

    if has_ref:
        file_name = os.path.basename(file_field.name)
        lower = file_name.lower()
        is_pdf = lower.endswith('.pdf')
        is_image = lower.endswith(('.jpg', '.jpeg', '.png'))
        try:
            file_exists = file_field.storage.exists(file_field.name)
            if file_exists:
                file_url = file_field.url
                file_size = _format_file_size(file_field.size)
        except Exception:
            file_exists = False

    download_url = f"{file_url}?download=1" if file_url else ''
    resolved_viewer_id = str(viewer_id or f'docv_{abs(hash((title, file_name))) % 100000}')
    if resolved_viewer_id and not resolved_viewer_id[0].isalpha():
        resolved_viewer_id = f'docv_{resolved_viewer_id}'

    return {
        'title': title,
        'has_ref': has_ref,
        'file_exists': file_exists,
        'file_url': file_url,
        'download_url': download_url,
        'file_name': file_name,
        'file_size': file_size,
        'is_pdf': is_pdf,
        'is_image': is_image,
        'empty_message': empty_message or f'No {title} uploaded for this record.',
        'uploaded_by': uploaded_by,
        'uploaded_at': uploaded_at,
        'viewer_id': resolved_viewer_id,
    }
