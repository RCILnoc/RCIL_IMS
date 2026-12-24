"""Lightweight in-process background thread that executes due weekly backups."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from .backup_service import run_scheduled_weekly_backup_if_due, write_backup_log

_LOCK = threading.Lock()
_STARTED = False
_STOP_EVENT = threading.Event()


def _should_start_scheduler() -> bool:
    if os.environ.get('DISABLE_BACKUP_SCHEDULER') == '1':
        return False
    if 'pytest' in sys.modules or 'test' in sys.argv:
        return False

    argv0 = Path(sys.argv[0]).name.lower() if sys.argv else ''
    if argv0 == 'manage.py':
        if len(sys.argv) < 2 or sys.argv[1] != 'runserver':
            return False
        if '--noreload' not in sys.argv and os.environ.get('RUN_MAIN') != 'true':
            return False
    return True


def _scheduler_loop(interval_seconds: int = 900) -> None:
    if _STOP_EVENT.wait(20):
        return
    while not _STOP_EVENT.is_set():
        try:
            run_scheduled_weekly_backup_if_due()
        except Exception as exc:
            write_backup_log(f'Auto-scheduler check skipped/error: {exc}')
        if _STOP_EVENT.wait(interval_seconds):
            break


def start_weekly_backup_scheduler() -> bool:
    """Start the daemon weekly backup scheduler once when running as a web server."""
    global _STARTED
    if not _should_start_scheduler():
        return False
    with _LOCK:
        if _STARTED:
            return False
        thread = threading.Thread(
            target=_scheduler_loop,
            name='mpls-weekly-backup-scheduler',
            daemon=True,
        )
        thread.start()
        _STARTED = True
        return True
