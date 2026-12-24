"""Admin-only Web UI views for weekly backups, scheduling, export, and restore."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import CustomUser
from accounts.permissions import admin_required
from audit.models import ActivityLog
from audit.services import log_activity

from .backup_service import (
    DAYS_OF_WEEK,
    MAX_UPLOAD_BACKUP_BYTES,
    build_backup_zip_file,
    create_backup,
    delete_backup,
    get_backup_config,
    get_backup_root,
    get_schedule_status,
    get_wal_archive_status,
    get_windows_scheduler_status,
    is_backup_encryption_enabled,
    list_backups,
    register_windows_scheduler_task,
    restore_backup,
    save_backup_config,
)


class _AutoCleanupFile:
    """File-like wrapper that deletes a temporary zip archive once FileResponse closes it."""

    def __init__(self, path: Path):
        self._path = path
        self._fh = path.open('rb')

    def read(self, size=-1):
        return self._fh.read(size)

    def seek(self, offset, whence=0):
        return self._fh.seek(offset, whence)

    def tell(self):
        return self._fh.tell()

    def close(self):
        try:
            self._fh.close()
        finally:
            try:
                self._path.unlink(missing_ok=True)
            except OSError:
                pass


def _read_recent_backup_logs(limit: int = 25) -> list[str]:
    log_file = Path(get_backup_root().parent) / 'logs' / 'backup.log'
    if not log_file.exists():
        from django.conf import settings

        log_file = Path(getattr(settings, 'LOG_DIR', Path(settings.BASE_DIR) / 'logs')) / 'backup.log'
    if not log_file.exists():
        return []
    try:
        lines = log_file.read_text(encoding='utf-8', errors='replace').splitlines()
        return list(reversed(lines[-limit:]))
    except OSError:
        return []


def _record_restore_audit(username: str, source_label: str, safety_id: str | None, request) -> None:
    try:
        restored_user = CustomUser.objects.filter(username=username).first()
        log_activity(
            user=restored_user,
            action=ActivityLog.Action.SETTINGS,
            module='Backup & Restore',
            transaction_id=source_label,
            remarks=(
                f'Restored database and media from {source_label}'
                + (f' (pre-restore safety snapshot: {safety_id})' if safety_id else '')
            ),
            request=request,
        )
    except Exception:
        pass


@admin_required
def backup_dashboard(request):
    """Display weekly schedule status, snapshot history, upload-restore, and recovery guide."""
    backup_root = get_backup_root()
    config = get_backup_config(backup_root)
    schedule = get_schedule_status(config, backup_root=backup_root)
    snapshots = list_backups(backup_root)
    total_bytes = sum(s['total_size_bytes'] for s in snapshots)
    win_task = get_windows_scheduler_status()
    daily_task = get_windows_scheduler_status('MPLS_NOC_IMS_Daily_PG_Backup')
    wal_status = get_wal_archive_status()
    from django.db import connection

    return render(
        request,
        'accounts/backups.html',
        {
            'config': config,
            'schedule': schedule,
            'snapshots': snapshots,
            'total_size_mb': total_bytes / (1024 * 1024),
            'backup_root': str(backup_root),
            'days_of_week': DAYS_OF_WEEK,
            'win_task': win_task,
            'daily_task': daily_task,
            'wal_status': wal_status,
            'encryption_enabled': is_backup_encryption_enabled(),
            'db_vendor': connection.vendor,
            'recent_logs': _read_recent_backup_logs(25),
        },
    )


@admin_required
@require_POST
def backup_create(request):
    """Trigger an immediate verified daily, weekly, monthly, or manual backup snapshot."""
    requested_type = request.POST.get('backup_type', 'WEEKLY').upper()
    if requested_type not in ('DAILY', 'WEEKLY', 'MONTHLY', 'MANUAL'):
        requested_type = 'MANUAL'
    notes = request.POST.get('notes', '').strip()[:200]

    try:
        result = create_backup(
            backup_type=requested_type,
            created_by=request.user.username,
            notes=notes or f'Triggered from Web UI by {request.user.username}',
        )
        log_activity(
            user=request.user,
            action=ActivityLog.Action.SETTINGS,
            module='Backup & Restore',
            transaction_id=result['backup_id'],
            updated_value={
                'backup_type': result['backup_type'],
                'db_size_bytes': result['db_size_bytes'],
                'media_files': result['media_files'],
            },
            remarks=f"Created verified {result['backup_type'].lower()} backup {result['backup_id']}",
            request=request,
        )
        messages.success(
            request,
            f"Backup '{result['backup_id']}' created and verified ({result['db_size_bytes'] // 1024} KB database, {result['media_files']} media file(s)).",
        )
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    except Exception as exc:
        messages.error(request, f'Backup failed: {exc}')
    return redirect('accounts:backup_dashboard')


@admin_required
@require_POST
def backup_schedule_update(request):
    """Save automatic weekly backup schedule and optionally sync Windows Task Scheduler."""
    enabled = request.POST.get('enabled') == 'on'
    day_of_week = request.POST.get('day_of_week', 'Sunday').strip()
    time_str = request.POST.get('time', '23:00').strip()
    keep_raw = request.POST.get('keep_count', '12').strip()
    sync_windows = request.POST.get('sync_windows_task') == 'on'

    if day_of_week not in DAYS_OF_WEEK:
        messages.error(request, 'Please select a valid day of the week.')
        return redirect('accounts:backup_dashboard')

    try:
        hh_str, mm_str = time_str.split(':')
        hh, mm = int(hh_str), int(mm_str)
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError
        normalized_time = f'{hh:02d}:{mm:02d}'
    except ValueError:
        messages.error(request, 'Invalid backup time. Use 24-hour HH:MM format.')
        return redirect('accounts:backup_dashboard')

    try:
        keep_count = int(keep_raw)
        if not (1 <= keep_count <= 104):
            raise ValueError
    except ValueError:
        messages.error(request, 'Retention count must be between 1 and 104 snapshots.')
        return redirect('accounts:backup_dashboard')

    prev = get_backup_config()
    save_backup_config(
        {
            'enabled': enabled,
            'day_of_week': day_of_week,
            'time': normalized_time,
            'keep_count': keep_count,
            'schedule_updated_at': timezone.localtime().isoformat(),
        }
    )
    log_activity(
        user=request.user,
        action=ActivityLog.Action.SETTINGS,
        module='Backup & Restore',
        previous_value={
            'enabled': prev.get('enabled'),
            'day_of_week': prev.get('day_of_week'),
            'time': prev.get('time'),
            'keep_count': prev.get('keep_count'),
        },
        updated_value={
            'enabled': enabled,
            'day_of_week': day_of_week,
            'time': normalized_time,
            'keep_count': keep_count,
        },
        remarks=f'Updated weekly backup schedule ({day_of_week} at {normalized_time})',
        request=request,
    )

    if sync_windows and enabled:
        ok, detail = register_windows_scheduler_task(
            day_of_week=day_of_week,
            start_time=normalized_time,
            keep_count=keep_count,
        )
        if ok:
            messages.success(request, f'Weekly schedule saved ({day_of_week} at {normalized_time}) and Windows Task Scheduler updated.')
        else:
            messages.warning(request, f'Schedule saved in app, but Windows Task Scheduler sync reported: {detail}')
    else:
        messages.success(request, f'Weekly backup schedule saved ({day_of_week} at {normalized_time}, keep {keep_count}).')

    return redirect('accounts:backup_dashboard')


@admin_required
@require_POST
def backup_sync_windows_task(request):
    """Register or update the Windows Task Scheduler weekly backup job."""
    cfg = get_backup_config()
    ok, detail = register_windows_scheduler_task(
        day_of_week=cfg['day_of_week'],
        start_time=cfg['time'],
        keep_count=cfg['keep_count'],
    )
    if ok:
        messages.success(request, f"Windows Task Scheduler registered for every {cfg['day_of_week']} at {cfg['time']}.")
    else:
        messages.error(request, f'Could not register Windows Task Scheduler job: {detail}')
    return redirect('accounts:backup_dashboard')


@admin_required
def backup_download(request, snapshot_id: str):
    """Download any backup snapshot as a portable .zip bundle."""
    try:
        zip_path = build_backup_zip_file(snapshot_id)
    except ValidationError as exc:
        raise Http404('; '.join(exc.messages)) from exc

    log_activity(
        user=request.user,
        action=ActivityLog.Action.EXCEL_EXPORT,
        module='Backup & Restore',
        transaction_id=snapshot_id,
        remarks=f'Downloaded portable ZIP backup for {snapshot_id}',
        request=request,
    )
    download_name = snapshot_id if snapshot_id.lower().endswith('.zip') else f'{snapshot_id}.zip'
    return FileResponse(
        _AutoCleanupFile(zip_path),
        as_attachment=True,
        filename=download_name,
        content_type='application/zip',
    )


@admin_required
@require_POST
def backup_restore(request, snapshot_id: str):
    """Restore database and media from an existing snapshot after creating a safety snapshot."""
    try:
        result = restore_backup(
            source=snapshot_id,
            create_safety_backup=True,
            restored_by=request.user.username,
        )
        _record_restore_audit(request.user.username, result['source'], result['safety_snapshot_id'], request)
        safety_note = (
            f" Pre-restore safety snapshot saved as '{result['safety_snapshot_id']}'."
            if result['safety_snapshot_id']
            else ''
        )
        messages.success(
            request,
            f"Database and media restored from '{result['source']}' ({result['restored_media_files']} media file(s)).{safety_note}",
        )
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    except Exception as exc:
        messages.error(request, f'Restore failed: {exc}')
    return redirect('accounts:backup_dashboard')


@admin_required
@require_POST
def backup_upload_restore(request):
    """Validate an uploaded .zip or .sqlite3 backup file and restore live data from it."""
    uploaded = request.FILES.get('backup_file')
    if not uploaded:
        messages.error(request, 'Please select a .zip or .sqlite3 backup file to upload.')
        return redirect('accounts:backup_dashboard')

    ext = Path(uploaded.name).suffix.lower()
    if ext not in ('.zip', '.sqlite3', '.db', '.dump', '.enc'):
        messages.error(request, 'Unsupported file type. Upload a .zip bundle, .dump/.enc, or .sqlite3 file.')
        return redirect('accounts:backup_dashboard')

    if uploaded.size > MAX_UPLOAD_BACKUP_BYTES:
        messages.error(request, 'Uploaded backup exceeds the 250 MB limit.')
        return redirect('accounts:backup_dashboard')

    fd, tmp_name = tempfile.mkstemp(prefix='upload_restore_', suffix=ext)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with tmp_path.open('wb') as dest:
            for chunk in uploaded.chunks():
                dest.write(chunk)

        result = restore_backup(
            source=tmp_path,
            create_safety_backup=True,
            restored_by=request.user.username,
        )
        _record_restore_audit(request.user.username, uploaded.name, result['safety_snapshot_id'], request)
        safety_note = (
            f" Pre-restore safety snapshot saved as '{result['safety_snapshot_id']}'."
            if result['safety_snapshot_id']
            else ''
        )
        messages.success(
            request,
            f"Restored database and media from uploaded file '{uploaded.name}' ({result['restored_media_files']} media file(s)).{safety_note}",
        )
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    except Exception as exc:
        messages.error(request, f'Upload restore failed: {exc}')
    finally:
        tmp_path.unlink(missing_ok=True)

    return redirect('accounts:backup_dashboard')


@admin_required
@require_POST
def backup_delete(request, snapshot_id: str):
    """Delete a backup snapshot from BACKUP_ROOT."""
    try:
        delete_backup(snapshot_id)
        log_activity(
            user=request.user,
            action=ActivityLog.Action.SETTINGS,
            module='Backup & Restore',
            transaction_id=snapshot_id,
            remarks=f'Deleted backup snapshot {snapshot_id}',
            request=request,
        )
        messages.success(request, f"Backup snapshot '{snapshot_id}' deleted.")
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    return redirect('accounts:backup_dashboard')
