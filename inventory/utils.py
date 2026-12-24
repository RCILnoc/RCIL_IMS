import re
import secrets
from datetime import date, datetime, time, timedelta
from pathlib import Path
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme


ALLOWED_DOCUMENT_EXTENSIONS = ('pdf', 'jpg', 'jpeg')
ALLOWED_ATTACHMENT_EXTENSIONS = ('pdf', 'jpg', 'jpeg', 'png', 'doc', 'docx', 'xls', 'xlsx', 'csv', 'txt')


def validate_upload_size(uploaded_file, max_bytes: int | None = None, label: str = 'Uploaded file'):
    """Reject uploaded files exceeding MAX_UPLOAD_FILE_BYTES (default 20 MB)."""
    if not uploaded_file:
        return uploaded_file
    limit = max_bytes or getattr(settings, 'MAX_UPLOAD_FILE_BYTES', 20 * 1024 * 1024)
    size = getattr(uploaded_file, 'size', None)
    if size is not None and size > limit:
        max_mb = max(1, limit // (1024 * 1024))
        raise ValidationError(f'{label} exceeds the maximum allowed size of {max_mb} MB.')
    return uploaded_file


def validate_document_file(
    uploaded_file,
    label: str = 'Document',
    allowed_exts: tuple[str, ...] = ALLOWED_DOCUMENT_EXTENSIONS,
):
    """Validate uploaded PDF/JPG/JPEG document extension, non-empty payload, and size."""
    if not uploaded_file:
        return uploaded_file
    ext = Path(getattr(uploaded_file, 'name', '') or '').suffix.lower().lstrip('.')
    if ext not in allowed_exts:
        allowed_str = ', '.join(e.upper() for e in allowed_exts)
        raise ValidationError(f'{label} must be a {allowed_str} file.')
    size = getattr(uploaded_file, 'size', None)
    if size is not None and size <= 0:
        raise ValidationError(f'{label} cannot be empty.')
    validate_upload_size(uploaded_file, label=label)
    magic_signatures = {
        'pdf': b'%PDF-',
        'jpg': b'\xff\xd8\xff',
        'jpeg': b'\xff\xd8\xff',
        'png': b'\x89PNG\r\n\x1a\n',
    }
    expected_sig = magic_signatures.get(ext)
    if expected_sig and hasattr(uploaded_file, 'read'):
        try:
            header = uploaded_file.read(12) or b''
        finally:
            if hasattr(uploaded_file, 'seek'):
                uploaded_file.seek(0)
        if isinstance(header, str):
            header = header.encode('latin-1', errors='ignore')
        if not header.startswith(expected_sig):
            raise ValidationError(f'{label} content does not match a valid {ext.upper()} file.')
    return uploaded_file


def get_safe_next_url(request):
    """Returns a validated same-host redirect URL from POST/GET 'next', or None."""
    next_url = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return next_url
    return None


def parse_int_param(raw_val: str | None) -> int | None:
    """Safely parse a positive integer query parameter; returns None when blank or malformed."""
    val = (raw_val or '').strip()
    if not val or not val.isdigit():
        return None
    parsed = int(val)
    return parsed if parsed > 0 else None


def parse_date_param(raw_val: str | None) -> date | None:
    """Safely parse an ISO YYYY-MM-DD date parameter; returns None when blank or invalid."""
    val = (raw_val or '').strip()
    if not val:
        return None
    try:
        return date.fromisoformat(val)
    except ValueError:
        return None


def date_range_bounds(start_str: str | None, end_str: str | None):
    """Convert YYYY-MM-DD date strings into timezone-aware [start, end_exclusive) datetime bounds."""
    tz = timezone.get_current_timezone()
    start_d = parse_date_param(start_str)
    end_d = parse_date_param(end_str)
    start_dt = timezone.make_aware(datetime.combine(start_d, time.min), tz) if start_d else None
    end_dt_excl = timezone.make_aware(datetime.combine(end_d + timedelta(days=1), time.min), tz) if end_d else None
    return start_dt, end_dt_excl


def get_page_size(default: int = 25) -> int:
    """Return cached SystemSetting.items_per_page clamped to [10, 200] without repeated DB hits."""
    cached = cache.get('system_items_per_page_v1')
    if isinstance(cached, int) and 10 <= cached <= 200:
        return cached
    try:
        from accounts.models import SystemSetting

        val = SystemSetting.get_solo().items_per_page or default
    except Exception:
        val = default
    clamped = max(10, min(200, int(val)))
    cache.set('system_items_per_page_v1', clamped, 60)
    return clamped


def invalidate_dashboard_cache() -> None:
    """Clear short-lived dashboard KPI and settings caches after stock or configuration changes."""
    cache.delete('dashboard_kpis_payload_v1')


def issue_submission_token(user_id: int | None) -> str:
    """Generate a single-use form submission token for double-submit protection."""
    return secrets.token_urlsafe(16)


def claim_submission_token(request) -> bool:
    """
    Atomically claim a POST submission token if present.
    Returns True if valid (or absent for programmatic/API clients), False on duplicate replay.
    """
    token = (request.POST.get('_submission_token') or '').strip()
    if not token:
        return True
    uid = getattr(getattr(request, 'user', None), 'pk', None) or 0
    key = f'ims_sub_tok_{uid}_{token[:40]}'
    return bool(cache.add(key, 1, 300))


def _scan_max_sequence(model_class, field_name: str, prefix: str) -> int:
    pattern = re.compile(rf'^{re.escape(prefix)}-(\d+)$')
    max_num = 0
    existing_codes = model_class.objects.filter(**{f'{field_name}__startswith': f'{prefix}-'}).values_list(
        field_name, flat=True
    )
    for code in existing_codes:
        if not code:
            continue
        match = pattern.match(code.strip())
        if match:
            num = int(match.group(1))
            if num > max_num:
                max_num = num
    return max_num


def sync_sequence_counter_if_manual(model_class, field_name: str, prefix: str, code_value: str) -> None:
    """Ensure SequenceCounter advances when an explicit manual code (e.g. INV-00500) is saved."""
    if not code_value:
        return
    pattern = re.compile(rf'^{re.escape(prefix)}-(\d+)$')
    match = pattern.match(code_value.strip())
    if not match:
        return
    num = int(match.group(1))
    from inventory.models import SequenceCounter

    key = f'{model_class._meta.label_lower}:{field_name}:{prefix}'
    with transaction.atomic():
        counter = SequenceCounter.objects.select_for_update().filter(sequence_key=key).first()
        if counter is None:
            initial = max(num, _scan_max_sequence(model_class, field_name, prefix))
            try:
                SequenceCounter.objects.create(sequence_key=key, last_value=initial)
            except IntegrityError:
                counter = SequenceCounter.objects.select_for_update().get(sequence_key=key)
                if initial > counter.last_value:
                    counter.last_value = initial
                    counter.save(update_fields=['last_value', 'updated_at'])
        elif num > counter.last_value:
            counter.last_value = num
            counter.save(update_fields=['last_value', 'updated_at'])


def generate_sequence_code(model_class, field_name: str, prefix: str, width: int = 5) -> str:
    """
    Generates a monotonically increasing human-readable code such as INV-00001 in O(1) time
    using a row-locked SequenceCounter (safe under PostgreSQL concurrency and at 10-lakh scale).
    """
    from inventory.models import SequenceCounter

    key = f'{model_class._meta.label_lower}:{field_name}:{prefix}'
    with transaction.atomic():
        counter = SequenceCounter.objects.select_for_update().filter(sequence_key=key).first()
        if counter is None:
            initial = _scan_max_sequence(model_class, field_name, prefix)
            try:
                counter = SequenceCounter.objects.create(sequence_key=key, last_value=initial)
                counter = SequenceCounter.objects.select_for_update().get(pk=counter.pk)
            except IntegrityError:
                counter = SequenceCounter.objects.select_for_update().get(sequence_key=key)

        next_val = counter.last_value + 1
        candidate = f'{prefix}-{next_val:0{width}d}'
        # Guard against out-of-band manual inserts (e.g. fixtures/loaddata)
        if model_class.objects.filter(**{field_name: candidate}).exists():
            next_val = max(next_val, _scan_max_sequence(model_class, field_name, prefix)) + 1
            candidate = f'{prefix}-{next_val:0{width}d}'

        counter.last_value = next_val
        counter.save(update_fields=['last_value', 'updated_at'])
        return candidate
