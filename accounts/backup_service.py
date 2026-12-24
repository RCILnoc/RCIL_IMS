"""Unified weekly backup, verification, export, and disaster-recovery restore service."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import psycopg
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connections
from django.utils import timezone

DAYS_OF_WEEK = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
DAY_NAME_TO_INDEX = {name: idx for idx, name in enumerate(DAYS_OF_WEEK)}

BACKUP_TYPE_PREFIX = {
    'DAILY': 'daily',
    'WEEKLY': 'weekly',
    'MONTHLY': 'monthly',
    'MANUAL': 'manual',
    'PRE_RESTORE': 'pre_restore',
}
PREFIX_TO_BACKUP_TYPE = {
    'daily_': 'DAILY',
    'weekly_': 'WEEKLY',
    'monthly_': 'MONTHLY',
    'manual_': 'MANUAL',
    'pre_restore_': 'PRE_RESTORE',
}
DEFAULT_TIER_RETENTION = {
    'DAILY': 30,
    'WEEKLY': 12,
    'MONTHLY': 12,
    'MANUAL': 12,
    'PRE_RESTORE': 12,
}

_ENC_MAGIC = b'MPLS_AES256GCM_V1\n'
_ENC_CHUNK_SIZE = 4 * 1024 * 1024

REQUIRED_TABLES = (
    'django_migrations',
    'accounts_customuser',
    'inventory_inventoryitem',
)

SUMMARY_TABLES = {
    'items': 'inventory_inventoryitem',
    'outgoing': 'outgoing_outgoingissue',
    'inward': 'inward_inwardreceipt',
    'returns': 'returns_returnedfaultyitem',
    'transfers': 'transfers_interdivisiontransfer',
    'users': 'accounts_customuser',
    'logs': 'audit_activitylog',
}

MAX_UPLOAD_BACKUP_BYTES = 250 * 1024 * 1024  # 250 MB safety cap


def get_backup_root(backup_root: str | Path | None = None) -> Path:
    """Return the resolved root directory used to store backup snapshots."""
    raw = backup_root or getattr(settings, 'BACKUP_ROOT', None) or (Path(settings.BASE_DIR) / 'backups')
    root = Path(raw)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _get_log_file() -> Path:
    log_dir = Path(getattr(settings, 'LOG_DIR', Path(settings.BASE_DIR) / 'logs'))
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / 'backup.log'


def write_backup_log(message: str) -> None:
    """Append a timestamped entry to logs/backup.log without raising on I/O issues."""
    try:
        stamp = timezone.localtime().strftime('%Y-%m-%d %H:%M:%S')
        with _get_log_file().open('a', encoding='utf-8') as fh:
            fh.write(f'[{stamp}] {message}\n')
    except OSError:
        pass


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return timezone.localtime(dt)


def _default_config() -> dict:
    now_iso = timezone.localtime().isoformat()
    return {
        'enabled': True,
        'day_of_week': 'Sunday',
        'time': '23:00',
        'keep_count': 12,
        'daily_keep_count': 30,
        'monthly_keep_count': 12,
        'schedule_updated_at': now_iso,
        'last_auto_backup_at': None,
        'last_backup_at': None,
        'last_backup_id': None,
        'last_backup_type': None,
        'last_backup_status': 'Never run',
        'last_backup_error': '',
        'last_restore_at': None,
        'last_restore_source': None,
    }


def _config_path(backup_root: Path) -> Path:
    return backup_root / 'backup_config.json'


def get_backup_config(backup_root: str | Path | None = None) -> dict:
    """Load backup schedule and state configuration from backup_config.json."""
    root = get_backup_root(backup_root)
    cfg_file = _config_path(root)
    cfg = _default_config()
    if not cfg_file.exists():
        _atomic_write_json(cfg_file, cfg)
        return cfg

    try:
        raw = json.loads(cfg_file.read_text(encoding='utf-8'))
        if isinstance(raw, dict):
            cfg.update(raw)
    except (OSError, json.JSONDecodeError):
        return cfg

    if cfg.get('day_of_week') not in DAY_NAME_TO_INDEX:
        cfg['day_of_week'] = 'Sunday'
    if not re.match(r'^\d{2}:\d{2}$', str(cfg.get('time', ''))):
        cfg['time'] = '23:00'
    try:
        cfg['keep_count'] = max(1, min(104, int(cfg.get('keep_count', 12))))
    except (TypeError, ValueError):
        cfg['keep_count'] = 12
    try:
        cfg['daily_keep_count'] = max(1, min(365, int(cfg.get('daily_keep_count', 30))))
    except (TypeError, ValueError):
        cfg['daily_keep_count'] = 30
    try:
        cfg['monthly_keep_count'] = max(1, min(120, int(cfg.get('monthly_keep_count', 12))))
    except (TypeError, ValueError):
        cfg['monthly_keep_count'] = 12
    cfg['enabled'] = bool(cfg.get('enabled', True))
    return cfg


def save_backup_config(updates: dict, backup_root: str | Path | None = None) -> dict:
    """Atomically update backup_config.json and return the updated configuration."""
    root = get_backup_root(backup_root)
    cfg = get_backup_config(root)
    cfg.update(updates)
    _atomic_write_json(_config_path(root), cfg)
    return cfg


def _atomic_write_json(target: Path, payload: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix='.cfg_', suffix='.tmp', dir=str(target.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _finalize_directory(temp_dir: Path, final_dir: Path) -> None:
    """Rename staging directory to final destination, retrying brief Windows AV/indexer locks."""
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8):
        try:
            os.rename(str(temp_dir), str(final_dir))
            return
        except PermissionError:
            time.sleep(delay)
    shutil.move(str(temp_dir), str(final_dir))


def get_schedule_status(config: dict | None = None, now: datetime | None = None, backup_root: str | Path | None = None) -> dict:
    """Compute the previous/next weekly schedule window and whether an automatic backup is due."""
    cfg = config if config is not None else get_backup_config(backup_root)
    now_local = timezone.localtime(now) if now else timezone.localtime()
    if timezone.is_naive(now_local):
        now_local = timezone.make_aware(now_local, timezone.get_current_timezone())

    day_name = cfg.get('day_of_week', 'Sunday')
    target_weekday = DAY_NAME_TO_INDEX.get(day_name, 6)
    hh, mm = (int(part) for part in str(cfg.get('time', '23:00')).split(':'))

    days_back = (now_local.weekday() - target_weekday) % 7
    candidate = (now_local - timedelta(days=days_back)).replace(hour=hh, minute=mm, second=0, microsecond=0)
    if candidate > now_local:
        most_recent_slot = candidate - timedelta(days=7)
        next_slot = candidate
    else:
        most_recent_slot = candidate
        next_slot = candidate + timedelta(days=7)

    last_auto = _parse_iso_dt(cfg.get('last_auto_backup_at'))
    baseline = _parse_iso_dt(cfg.get('schedule_updated_at'))

    if not cfg.get('enabled', True):
        is_due = False
    elif baseline and baseline > most_recent_slot:
        is_due = False
    else:
        is_due = last_auto is None or last_auto < most_recent_slot

    return {
        'enabled': bool(cfg.get('enabled', True)),
        'day_of_week': day_name,
        'time': f'{hh:02d}:{mm:02d}',
        'most_recent_slot': most_recent_slot,
        'next_slot': next_slot,
        'last_auto_backup_at': last_auto,
        'is_due': is_due,
    }


@contextmanager
def _backup_lock(backup_root: Path, stale_seconds: int = 1800):
    lock_file = backup_root / '.backup.lock'
    if lock_file.exists():
        try:
            age = datetime.now().timestamp() - lock_file.stat().st_mtime
            if age > stale_seconds:
                lock_file.unlink(missing_ok=True)
        except OSError:
            pass

    try:
        fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise ValidationError('Another backup or restore job is currently running. Please retry in a moment.') from exc

    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump({'pid': os.getpid(), 'started_at': timezone.localtime().isoformat()}, fh)
        yield
    finally:
        try:
            lock_file.unlink(missing_ok=True)
        except OSError:
            pass


def _db_settings() -> tuple[str, dict]:
    db_cfg = settings.DATABASES['default']
    engine = db_cfg.get('ENGINE', '')
    if 'postgresql' in engine:
        return 'postgresql', db_cfg
    return 'sqlite3', db_cfg


def _open_sqlite(db_path_or_uri: str | Path, read_only: bool = False) -> sqlite3.Connection:
    raw = str(db_path_or_uri)
    if raw.startswith('file:'):
        return sqlite3.connect(raw, uri=True, timeout=30.0)
    if read_only:
        uri = Path(raw).resolve().as_uri() + '?mode=ro'
        return sqlite3.connect(uri, uri=True, timeout=15.0)
    return sqlite3.connect(raw, timeout=30.0)


def _file_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_sha256(file_path: Path) -> str:
    return _file_sha256(file_path)


def _get_encryption_key_bytes() -> bytes | None:
    raw = str(getattr(settings, 'BACKUP_ENCRYPTION_KEY', '') or '').strip()
    if not raw:
        return None
    return hashlib.sha256(raw.encode('utf-8')).digest()


def is_backup_encryption_enabled() -> bool:
    return _get_encryption_key_bytes() is not None


def encrypt_file_aes256(src_path: Path, dst_path: Path, key_bytes: bytes | None = None) -> str:
    """Stream-encrypt a file using AES-256-GCM with per-chunk index authentication."""
    key = key_bytes or _get_encryption_key_bytes()
    if not key:
        raise ValidationError('BACKUP_ENCRYPTION_KEY is not configured.')
    aesgcm = AESGCM(key)
    digest = hashlib.sha256()
    with src_path.open('rb') as src, dst_path.open('wb') as dst:
        dst.write(_ENC_MAGIC)
        digest.update(_ENC_MAGIC)
        chunk_idx = 0
        while True:
            chunk = src.read(_ENC_CHUNK_SIZE)
            if not chunk:
                break
            nonce = os.urandom(12)
            ct = aesgcm.encrypt(nonce, chunk, chunk_idx.to_bytes(8, 'big'))
            frame = nonce + struct.pack('>I', len(ct)) + ct
            dst.write(frame)
            digest.update(frame)
            chunk_idx += 1
        eof_marker = struct.pack('>I', 0)
        dst.write(eof_marker)
        digest.update(eof_marker)
    return digest.hexdigest()


def decrypt_file_aes256(src_path: Path, dst_path: Path, key_bytes: bytes | None = None) -> None:
    """Verify AES-256-GCM tags and decrypt a streamed backup archive."""
    key = key_bytes or _get_encryption_key_bytes()
    if not key:
        raise ValidationError('BACKUP_ENCRYPTION_KEY is required to decrypt this backup file.')
    aesgcm = AESGCM(key)
    try:
        with src_path.open('rb') as src, dst_path.open('wb') as dst:
            header = src.read(len(_ENC_MAGIC))
            if header != _ENC_MAGIC:
                raise ValidationError('Unsupported encrypted backup format.')
            chunk_idx = 0
            saw_eof = False
            while True:
                head = src.read(12)
                if not head:
                    break
                if len(head) == 4 and head == struct.pack('>I', 0):
                    saw_eof = True
                    break
                if len(head) != 12:
                    raise ValidationError('Corrupted or truncated encrypted backup stream.')
                len_bytes = src.read(4)
                if len(len_bytes) != 4:
                    raise ValidationError('Corrupted encrypted backup chunk header.')
                ct_len = struct.unpack('>I', len_bytes)[0]
                if ct_len == 0 or ct_len > (_ENC_CHUNK_SIZE + 1024):
                    raise ValidationError('Invalid encrypted backup chunk size.')
                ct = src.read(ct_len)
                if len(ct) != ct_len:
                    raise ValidationError('Truncated encrypted backup payload.')
                pt = aesgcm.decrypt(head, ct, chunk_idx.to_bytes(8, 'big'))
                dst.write(pt)
                chunk_idx += 1
            if not saw_eof:
                raise ValidationError('Encrypted backup is missing end-of-stream marker.')
    except (InvalidTag, OSError) as exc:
        dst_path.unlink(missing_ok=True)
        raise ValidationError('Backup decryption failed: invalid BACKUP_ENCRYPTION_KEY or tampered file.') from exc


def _win_creation_flags() -> int:
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0


def _restrict_path_acl(target: Path) -> None:
    """Restrict snapshot/backup permissions to the service user and SYSTEM."""
    try:
        if os.name == 'nt':
            current_user = os.environ.get('USERNAME', '')
            if current_user:
                grant_user = f'{current_user}:(OI)(CI)F' if target.is_dir() else f'{current_user}:F'
                grant_sys = 'SYSTEM:(OI)(CI)F' if target.is_dir() else 'SYSTEM:F'
                subprocess.run(
                    ['icacls', str(target), '/inheritance:r', '/grant:r', grant_user, grant_sys],
                    capture_output=True,
                    text=True,
                    creationflags=_win_creation_flags(),
                    check=False,
                )
        else:
            os.chmod(target, 0o700 if target.is_dir() else 0o600)
    except OSError:
        pass


def _resolve_pg_tool(tool_name: str) -> str:
    """Locate PostgreSQL client tools (pg_dump / pg_restore / psql) reliably."""
    exe_name = f'{tool_name}.exe' if os.name == 'nt' and not tool_name.endswith('.exe') else tool_name
    configured_dir = str(getattr(settings, 'PG_BIN_DIR', '') or '').strip()
    candidates = []
    if configured_dir:
        candidates.append(Path(configured_dir) / exe_name)
    if os.name == 'nt':
        candidates.append(Path(r'C:\Users\NOC-IT\PostgreSQL\17\bin') / exe_name)
        candidates.append(Path(r'C:\Program Files\PostgreSQL\17\bin') / exe_name)
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return str(cand)
    found = shutil.which(exe_name) or shutil.which(tool_name)
    if found:
        return found
    raise ValidationError(f'{tool_name} executable not found. Configure PG_BIN_DIR or install PostgreSQL client tools.')


def _get_pg_summary_counts(db_cfg: dict) -> tuple[dict, str | None]:
    """Query live PostgreSQL table counts and current WAL filename read-only."""
    counts = {}
    wal_segment = None
    try:
        conn = psycopg.connect(
            dbname=str(db_cfg.get('NAME') or 'railway_inventory'),
            user=str(db_cfg.get('USER') or 'postgres'),
            password=str(db_cfg.get('PASSWORD') or ''),
            host=str(db_cfg.get('HOST') or '127.0.0.1'),
            port=str(db_cfg.get('PORT') or '5432'),
            connect_timeout=5,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public';"
                )
                tables = {row[0] for row in cur.fetchall()}
                for label, table_name in SUMMARY_TABLES.items():
                    if table_name in tables:
                        cur.execute(f'SELECT COUNT(*) FROM "{table_name}";')
                        counts[label] = int(cur.fetchone()[0])
                    else:
                        counts[label] = 0
                try:
                    cur.execute("SELECT pg_walfile_name(pg_current_wal_lsn());")
                    row = cur.fetchone()
                    wal_segment = row[0] if row else None
                except psycopg.Error:
                    wal_segment = None
        finally:
            conn.close()
    except psycopg.Error:
        return {}, None
    return counts, wal_segment


def _verify_pg_dump_archive(dump_path: Path) -> None:
    pg_restore_bin = _resolve_pg_tool('pg_restore')
    proc = subprocess.run(
        [pg_restore_bin, '--list', str(dump_path)],
        capture_output=True,
        text=True,
        creationflags=_win_creation_flags(),
        check=False,
    )
    if proc.returncode != 0:
        raise ValidationError(f'PostgreSQL dump TOC verification failed: {proc.stderr.strip() or proc.stdout.strip()}')
    toc = proc.stdout or ''
    if 'accounts_customuser' not in toc or 'inventory_inventoryitem' not in toc:
        raise ValidationError('Not a valid MPLS NOC IMS PostgreSQL backup (missing required application tables).')


def get_wal_archive_status() -> dict:
    """Inspect configured PostgreSQL WAL archive directory for PITR health."""
    db_engine, _ = _db_settings()
    raw = str(getattr(settings, 'WAL_ARCHIVE_DIR', '') or '').strip()
    if not raw and db_engine == 'postgresql':
        fallback = Path(r'C:\Users\NOC-IT\PostgreSQL\wal_archive')
        if fallback.exists():
            raw = str(fallback)
    if db_engine != 'postgresql' and not raw:
        return {'configured': False, 'path': '', 'segment_count': 0, 'total_size_bytes': 0, 'latest_segment': '', 'latest_at': None}
    if not raw:
        return {'configured': False, 'path': '', 'segment_count': 0, 'total_size_bytes': 0, 'latest_segment': '', 'latest_at': None}
    wal_dir = Path(raw)
    if not wal_dir.exists() or not wal_dir.is_dir():
        return {'configured': False, 'path': raw, 'segment_count': 0, 'total_size_bytes': 0, 'latest_segment': '', 'latest_at': None}

    segments = [
        p for p in wal_dir.iterdir()
        if p.is_file() and re.match(r'^[0-9A-Fa-f]{24}(\.backup)?$', p.name)
    ]
    total_bytes = sum(p.stat().st_size for p in segments)
    latest = max(segments, key=lambda p: p.stat().st_mtime) if segments else None
    latest_at = (
        timezone.localtime(datetime.fromtimestamp(latest.stat().st_mtime, tz=timezone.get_current_timezone()))
        if latest
        else None
    )
    return {
        'configured': True,
        'path': str(wal_dir),
        'segment_count': len(segments),
        'total_size_bytes': total_bytes,
        'latest_segment': latest.name if latest else '',
        'latest_at': latest_at,
    }


def inspect_sqlite_file(db_path: Path, require_app_tables: bool = False) -> dict:
    """Verify SQLite integrity and inspect record counts read-only."""
    info = {
        'integrity_ok': False,
        'integrity_message': 'Database file missing',
        'record_counts': {},
        'has_app_tables': False,
    }
    if not db_path.exists() or not db_path.is_file():
        return info

    conn = None
    try:
        conn = _open_sqlite(db_path, read_only=True)
        check_row = conn.execute('PRAGMA integrity_check;').fetchone()
        check_val = check_row[0] if check_row else 'error'
        if check_val != 'ok':
            info['integrity_message'] = f'Integrity check failed: {check_val}'
            return info

        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        has_required = all(tbl in tables for tbl in REQUIRED_TABLES)
        info['has_app_tables'] = has_required
        if require_app_tables and not has_required:
            info['integrity_message'] = 'Not a valid MPLS NOC IMS database (missing required tables).'
            return info

        counts = {}
        for label, table_name in SUMMARY_TABLES.items():
            if table_name in tables:
                counts[label] = int(conn.execute(f'SELECT COUNT(*) FROM "{table_name}";').fetchone()[0])
            else:
                counts[label] = 0
        info['record_counts'] = counts
        info['integrity_ok'] = True
        info['integrity_message'] = 'Verified (PRAGMA ok)'
        return info
    except sqlite3.Error as exc:
        info['integrity_message'] = f'SQLite error: {exc}'
        return info
    finally:
        if conn is not None:
            conn.close()


def _backup_sqlite(db_cfg: dict, dst_db_path: Path) -> dict:
    db_name = str(db_cfg.get('NAME', 'db.sqlite3'))
    if not db_name.startswith('file:') and not Path(db_name).exists():
        raise ValidationError(f'SQLite database file not found at {db_name}.')

    src = _open_sqlite(db_name, read_only=False)
    dst = sqlite3.connect(str(dst_db_path))
    try:
        with dst:
            src.backup(dst)
        check = dst.execute('PRAGMA integrity_check;').fetchone()[0]
        if check != 'ok':
            raise ValidationError(f'SQLite backup integrity check failed: {check}')
    finally:
        dst.close()
        src.close()

    inspect = inspect_sqlite_file(dst_db_path, require_app_tables=False)
    return {
        'db_filename': dst_db_path.name,
        'db_size_bytes': dst_db_path.stat().st_size,
        'db_sha256': _sqlite_sha256(dst_db_path),
        'record_counts': inspect['record_counts'],
    }


def _backup_postgresql(db_cfg: dict, dst_dump_path: Path) -> dict:
    db_name = str(db_cfg.get('NAME') or 'railway_inventory')
    db_user = str(db_cfg.get('USER') or 'postgres')
    db_pass = str(db_cfg.get('PASSWORD') or '')
    db_host = str(db_cfg.get('HOST') or 'localhost')
    db_port = str(db_cfg.get('PORT') or '5432')

    pg_dump_bin = _resolve_pg_tool('pg_dump')
    env = os.environ.copy()
    env['PGPASSWORD'] = db_pass
    cmd = [pg_dump_bin, '-U', db_user, '-h', db_host, '-p', db_port, '-F', 'c', '-b', '-f', str(dst_dump_path), db_name]
    proc = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        creationflags=_win_creation_flags(),
        check=False,
    )
    if proc.returncode != 0:
        raise ValidationError(f'pg_dump failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}')

    _verify_pg_dump_archive(dst_dump_path)
    counts, wal_segment = _get_pg_summary_counts(db_cfg)
    return {
        'db_filename': dst_dump_path.name,
        'db_size_bytes': dst_dump_path.stat().st_size,
        'db_sha256': _file_sha256(dst_dump_path),
        'record_counts': counts,
        'wal_segment': wal_segment,
    }


def _create_media_zip_bundle(src_media_dir: Path, dst_zip_path: Path) -> int:
    count = 0
    with zipfile.ZipFile(dst_zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for root_dir, _, files in os.walk(src_media_dir):
            root_path = Path(root_dir)
            for fname in files:
                full = root_path / fname
                rel = full.relative_to(src_media_dir)
                zf.write(full, arcname=f'media/{rel.as_posix()}')
                count += 1
    return count


def _copy_media_snapshot(dst_media_dir: Path, backup_root: Path) -> int:
    media_root = Path(getattr(settings, 'MEDIA_ROOT', Path(settings.BASE_DIR) / 'media'))
    if not media_root.exists():
        dst_media_dir.mkdir(parents=True, exist_ok=True)
        return 0

    resolved_backup_root = backup_root.resolve()
    file_count = 0
    for root, dirs, files in os.walk(media_root):
        root_path = Path(root)
        # Guard against recursive copying if BACKUP_ROOT is ever nested inside MEDIA_ROOT,
        # and skip transient Excel import staging files.
        dirs[:] = [
            d for d in dirs
            if (root_path / d).resolve() != resolved_backup_root and d != 'import_staging'
        ]
        rel = root_path.relative_to(media_root)
        target_dir = dst_media_dir / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in files:
            shutil.copy2(root_path / fname, target_dir / fname)
            file_count += 1
    return file_count


def _build_restore_notes(manifest: dict) -> str:
    db_file = manifest['db_filename']
    enc_line = f"Encrypted   : Yes ({manifest.get('encryption_algorithm', 'AES-256-GCM')})\n" if manifest.get('encrypted') else 'Encrypted   : No\n'
    return (
        'MPLS NOC IMS - Backup Snapshot\n'
        f"Snapshot ID : {manifest['backup_id']}\n"
        f"Backup Type : {manifest['backup_type']}\n"
        f"Created At  : {manifest['created_at']}\n"
        f"DB Engine   : {manifest['db_engine']}\n"
        f"DB File     : {db_file}\n"
        f"{enc_line}"
        f"DB SHA-256  : {manifest['db_sha256']}\n\n"
        'How To Restore If Your Data Is Erased:\n'
        '1. If you can log in as Admin:\n'
        '   Open Administration -> Backup & Restore, locate this snapshot, and click Restore.\n'
        '2. If database is deleted/corrupted or you cannot log in:\n'
        '   a) Stop the running Django/Waitress server (keep PostgreSQL running for PG restores).\n'
        '   b) Run scripts\\restore_pg_backup.ps1 -Source latest -Yes (or scripts\\run_restore_backup.bat)\n'
        f"      or in PowerShell: .\\.venv\\Scripts\\python.exe manage.py restore_backup {manifest['backup_id']} --yes\n"
        '   c) Start the web server again.\n'
    )


def _prune_old_snapshots(backup_root: Path, prefix: str, keep_count: int) -> list[str]:
    if keep_count <= 0:
        return []
    candidates = sorted(
        [p for p in backup_root.iterdir() if p.is_dir() and p.name.startswith(f'{prefix}_')],
        key=lambda p: p.name,
        reverse=True,
    )
    media_backups_dir = backup_root / 'media_backups'
    pruned = []
    for old_dir in candidates[keep_count:]:
        shutil.rmtree(old_dir, ignore_errors=True)
        for ext in ('.zip', '.zip.enc'):
            orphan_media = media_backups_dir / f'media_{old_dir.name}{ext}'
            if orphan_media.exists():
                orphan_media.unlink(missing_ok=True)
        pruned.append(old_dir.name)
        write_backup_log(f'Pruned old backup: {old_dir.name}')
    return pruned


def _resolve_tier_retention(btype: str, cfg: dict, keep_count: int | None) -> int:
    if keep_count is not None:
        return keep_count
    if btype == 'DAILY':
        return int(cfg.get('daily_keep_count', 30))
    if btype == 'MONTHLY':
        return int(cfg.get('monthly_keep_count', 12))
    if btype == 'WEEKLY':
        return int(cfg.get('keep_count', 12))
    return max(int(cfg.get('keep_count', 12)), 10)


def create_backup(
    backup_type: str = 'MANUAL',
    backup_root: str | Path | None = None,
    keep_count: int | None = None,
    created_by: str = 'system',
    notes: str = '',
    now: datetime | None = None,
) -> dict:
    """Create an atomic, integrity-verified database + media + .env backup snapshot."""
    btype = backup_type.upper()
    if btype not in BACKUP_TYPE_PREFIX:
        raise ValidationError(f'Unsupported backup type: {backup_type}')

    root = get_backup_root(backup_root)
    cfg = get_backup_config(root)
    retention = _resolve_tier_retention(btype, cfg, keep_count)

    prefix = BACKUP_TYPE_PREFIX[btype]
    now_local = timezone.localtime(now) if now else timezone.localtime()
    stamp = now_local.strftime('%Y-%m-%d_%H%M%S')
    snapshot_id = f'{prefix}_{stamp}'
    final_dir = root / snapshot_id
    # Disambiguate if two backups happen within the same second (e.g., tests or rapid clicks)
    suffix = 1
    while final_dir.exists():
        snapshot_id = f'{prefix}_{stamp}_{suffix:02d}'
        final_dir = root / snapshot_id
        suffix += 1

    temp_dir = root / f'.tmp_{snapshot_id}'
    db_engine, db_cfg = _db_settings()
    enc_key = _get_encryption_key_bytes()
    write_backup_log(f'Starting {btype.lower()} backup (Engine={db_engine}, Encrypted={bool(enc_key)}, Target={final_dir})')

    with _backup_lock(root):
        try:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
            temp_dir.mkdir(parents=True, exist_ok=True)

            if db_engine == 'postgresql':
                db_meta = _backup_postgresql(db_cfg, temp_dir / 'railway_inventory.dump')
            else:
                db_meta = _backup_sqlite(db_cfg, temp_dir / 'db.sqlite3')

            media_stage = temp_dir / 'media'
            media_count = _copy_media_snapshot(media_stage, root)
            media_zip_name = f'media_{snapshot_id}.zip'
            media_zip_path = temp_dir / media_zip_name
            _create_media_zip_bundle(media_stage, media_zip_path)

            media_backups_dir = root / 'media_backups'
            media_backups_dir.mkdir(parents=True, exist_ok=True)

            env_file = Path(settings.BASE_DIR) / '.env'
            has_env = False
            if env_file.exists() and env_file.is_file():
                shutil.copy2(env_file, temp_dir / 'env.backup')
                has_env = True

            encrypted = False
            encrypted_db_sha256 = ''
            db_filename = db_meta['db_filename']
            media_archive_name = media_zip_name

            if enc_key is not None:
                plain_db = temp_dir / db_meta['db_filename']
                enc_db = temp_dir / f"{db_meta['db_filename']}.enc"
                encrypted_db_sha256 = encrypt_file_aes256(plain_db, enc_db, key_bytes=enc_key)
                plain_db.unlink(missing_ok=True)
                db_filename = enc_db.name

                enc_media = temp_dir / f'{media_zip_name}.enc'
                encrypt_file_aes256(media_zip_path, enc_media, key_bytes=enc_key)
                media_zip_path.unlink(missing_ok=True)
                shutil.rmtree(media_stage, ignore_errors=True)
                media_archive_name = enc_media.name
                shutil.copy2(enc_media, media_backups_dir / enc_media.name)

                plain_env = temp_dir / 'env.backup'
                if plain_env.exists():
                    encrypt_file_aes256(plain_env, temp_dir / 'env.backup.enc', key_bytes=enc_key)
                    plain_env.unlink(missing_ok=True)
                encrypted = True
            else:
                shutil.copy2(media_zip_path, media_backups_dir / media_zip_name)

            manifest = {
                'backup_id': snapshot_id,
                'backup_type': btype,
                'created_at': now_local.isoformat(),
                'created_by': created_by,
                'db_engine': db_engine,
                'db_filename': db_filename,
                'db_size_bytes': (temp_dir / db_filename).stat().st_size,
                'db_sha256': db_meta['db_sha256'],
                'encrypted': encrypted,
                'encryption_algorithm': 'AES-256-GCM' if encrypted else '',
                'encrypted_db_sha256': encrypted_db_sha256,
                'wal_segment': db_meta.get('wal_segment') or '',
                'media_files': media_count,
                'media_archive': media_archive_name,
                'separate_media_backup': str(media_backups_dir / media_archive_name),
                'has_env': has_env,
                'record_counts': db_meta['record_counts'],
                'notes': notes,
            }
            _atomic_write_json(temp_dir / 'manifest.json', manifest)
            (temp_dir / 'RESTORE_NOTES.txt').write_text(_build_restore_notes(manifest), encoding='utf-8')

            _finalize_directory(temp_dir, final_dir)
            if encrypted or db_engine == 'postgresql':
                _restrict_path_acl(final_dir)
                _restrict_path_acl(media_backups_dir)
            write_backup_log(f'Backup verified and saved cleanly to {final_dir}')

            pruned = []
            if btype in ('DAILY', 'WEEKLY', 'MONTHLY', 'MANUAL', 'PRE_RESTORE'):
                pruned = _prune_old_snapshots(root, prefix, retention)

            cfg_updates = {
                'last_backup_at': now_local.isoformat(),
                'last_backup_id': snapshot_id,
                'last_backup_type': btype,
                'last_backup_status': 'Success',
                'last_backup_error': '',
            }
            if btype == 'WEEKLY':
                cfg_updates['last_auto_backup_at'] = now_local.isoformat()
            save_backup_config(cfg_updates, root)

            manifest['path'] = str(final_dir)
            manifest['pruned'] = pruned
            return manifest
        except Exception as exc:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
            save_backup_config(
                {
                    'last_backup_status': 'Failed',
                    'last_backup_error': str(exc),
                },
                root,
            )
            write_backup_log(f'ERROR: {exc}')
            raise


def run_scheduled_weekly_backup_if_due(backup_root: str | Path | None = None, now: datetime | None = None) -> dict | None:
    """Run a weekly backup automatically if the configured weekly window is due."""
    root = get_backup_root(backup_root)
    cfg = get_backup_config(root)
    status = get_schedule_status(cfg, now=now, backup_root=root)
    if not status['is_due']:
        return None
    return create_backup(
        backup_type='WEEKLY',
        backup_root=root,
        keep_count=cfg.get('keep_count', 12),
        created_by='auto-scheduler',
        notes='Automated weekly schedule',
        now=now,
    )


def _dir_size_bytes(directory: Path) -> tuple[int, int]:
    total = 0
    files = 0
    for root, _, filenames in os.walk(directory):
        for fname in filenames:
            try:
                total += (Path(root) / fname).stat().st_size
                files += 1
            except OSError:
                pass
    return total, files


def _parse_timestamp_from_name(name: str, fallback_ts: float) -> datetime:
    match = re.search(r'(\d{4}-\d{2}-\d{2})_(\d{6})', name)
    if match:
        try:
            naive = datetime.strptime(f'{match.group(1)}_{match.group(2)}', '%Y-%m-%d_%H%M%S')
            return timezone.make_aware(naive, timezone.get_current_timezone())
        except ValueError:
            pass
    return timezone.localtime(datetime.fromtimestamp(fallback_ts, tz=timezone.get_current_timezone()))


def _inspect_directory_snapshot(entry: Path) -> dict:
    manifest_path = entry / 'manifest.json'
    manifest = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            manifest = {}

    btype = manifest.get('backup_type')
    if not btype:
        btype = next((v for p, v in PREFIX_TO_BACKUP_TYPE.items() if entry.name.startswith(p)), 'MANUAL')

    db_file = entry / (manifest.get('db_filename') or 'db.sqlite3')
    if not db_file.exists():
        for fallback_name in ('railway_inventory.dump.enc', 'railway_inventory.dump', 'db.sqlite3.enc', 'db.sqlite3'):
            if (entry / fallback_name).exists():
                db_file = entry / fallback_name
                break

    db_engine = manifest.get('db_engine') or ('postgresql' if '.dump' in db_file.name else 'sqlite3')
    is_encrypted = bool(manifest.get('encrypted')) or db_file.suffix == '.enc'
    created_at = _parse_iso_dt(manifest.get('created_at')) or _parse_timestamp_from_name(
        entry.name, entry.stat().st_mtime
    )
    total_size, _ = _dir_size_bytes(entry)
    media_dir = entry / 'media'
    media_files = manifest.get('media_files')
    if media_files is None:
        _, media_files = _dir_size_bytes(media_dir) if media_dir.exists() else (0, 0)

    if is_encrypted:
        expected_sha = manifest.get('encrypted_db_sha256')
        integrity_ok = db_file.exists() and db_file.stat().st_size > len(_ENC_MAGIC)
        if integrity_ok and expected_sha:
            integrity_ok = _file_sha256(db_file) == expected_sha
        integrity_msg = (
            f'Encrypted AES-256-GCM {db_engine} backup verified'
            if integrity_ok
            else 'Encrypted backup missing or SHA-256 mismatch'
        )
        record_counts = manifest.get('record_counts', {})
    elif db_engine == 'sqlite3':
        sqlite_info = inspect_sqlite_file(db_file, require_app_tables=False)
        integrity_ok = sqlite_info['integrity_ok']
        integrity_msg = sqlite_info['integrity_message']
        record_counts = sqlite_info['record_counts'] or manifest.get('record_counts', {})
    else:
        integrity_ok = db_file.exists() and db_file.stat().st_size > 0
        if integrity_ok and manifest.get('db_sha256'):
            integrity_ok = _file_sha256(db_file) == manifest['db_sha256']
        integrity_msg = 'PostgreSQL dump verified OK' if integrity_ok else 'Dump file missing or checksum mismatch'
        record_counts = manifest.get('record_counts', {})

    return {
        'id': entry.name,
        'kind': 'directory',
        'path': str(entry),
        'backup_type': btype,
        'created_at': created_at,
        'created_by': manifest.get('created_by', 'script'),
        'db_engine': db_engine,
        'db_filename': db_file.name,
        'db_size_bytes': db_file.stat().st_size if db_file.exists() else 0,
        'total_size_bytes': total_size,
        'media_files': media_files,
        'encrypted': is_encrypted,
        'has_env': (entry / 'env.backup').exists() or (entry / 'env.backup.enc').exists(),
        'integrity_ok': integrity_ok,
        'integrity_message': integrity_msg,
        'record_counts': record_counts,
        'notes': manifest.get('notes', ''),
    }


def _inspect_file_snapshot(entry: Path) -> dict:
    created_at = _parse_timestamp_from_name(entry.name, entry.stat().st_mtime)
    size_bytes = entry.stat().st_size
    if entry.suffix.lower() == '.zip':
        integrity_ok = False
        integrity_msg = 'Unchecked archive'
        manifest = {}
        names: list[str] = []
        try:
            with zipfile.ZipFile(entry, 'r') as zf:
                names = zf.namelist()
                bad = zf.testzip()
                has_db = any(
                    Path(n).name in ('db.sqlite3', 'db.sqlite3.enc', 'railway_inventory.dump', 'railway_inventory.dump.enc')
                    or n.endswith('.sqlite3')
                    for n in names
                )
                if 'manifest.json' in names:
                    try:
                        manifest = json.loads(zf.read('manifest.json').decode('utf-8'))
                    except (KeyError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
                        manifest = {}
                if bad is not None:
                    integrity_msg = f'Corrupt zip member: {bad}'
                elif not has_db:
                    integrity_msg = 'Archive contains no database file'
                else:
                    integrity_ok = True
                    integrity_msg = 'ZIP archive verified'
        except zipfile.BadZipFile:
            integrity_msg = 'Invalid ZIP archive'

        inferred_engine = 'postgresql' if any(
            Path(n).name.endswith(('.dump', '.dump.enc')) for n in names
        ) else 'sqlite3'
        inferred_media_files = sum(
            1 for n in names if n.startswith('media/') and not n.endswith('/')
        )

        return {
            'id': entry.name,
            'kind': 'zip',
            'path': str(entry),
            'backup_type': manifest.get('backup_type', 'ARCHIVE'),
            'created_at': created_at,
            'created_by': manifest.get('created_by', 'upload/archive'),
            'db_engine': manifest.get('db_engine', inferred_engine),
            'db_filename': entry.name,
            'db_size_bytes': size_bytes,
            'total_size_bytes': size_bytes,
            'media_files': int(manifest.get('media_files', inferred_media_files) or 0),
            'has_env': bool(
                manifest.get('has_env')
                or any(Path(n).name in ('.env', '.env.enc') for n in names)
            ),
            'encrypted': bool(
                manifest.get('encrypted')
                or any(n.endswith('.enc') for n in names)
            ),
            'integrity_ok': integrity_ok,
            'integrity_message': integrity_msg,
            'record_counts': manifest.get('record_counts') or {},
            'notes': manifest.get('notes') or 'ZIP backup bundle',
        }

    sqlite_info = inspect_sqlite_file(entry, require_app_tables=False)
    return {
        'id': entry.name,
        'kind': 'sqlite',
        'path': str(entry),
        'backup_type': 'SNAPSHOT',
        'created_at': created_at,
        'created_by': 'manual-copy',
        'db_engine': 'sqlite3',
        'db_filename': entry.name,
        'db_size_bytes': size_bytes,
        'total_size_bytes': size_bytes,
        'media_files': 0,
        'has_env': False,
        'integrity_ok': sqlite_info['integrity_ok'],
        'integrity_message': sqlite_info['integrity_message'],
        'record_counts': sqlite_info['record_counts'],
        'notes': 'Standalone SQLite backup file',
    }


def list_backups(backup_root: str | Path | None = None) -> list[dict]:
    """Return all available backup snapshots sorted newest first."""
    root = get_backup_root(backup_root)
    snapshots = []
    for entry in root.iterdir():
        if entry.name.startswith('.'):
            continue
        if entry.is_dir() and any(entry.name.startswith(p) for p in PREFIX_TO_BACKUP_TYPE):
            snapshots.append(_inspect_directory_snapshot(entry))
        elif entry.is_file() and entry.suffix.lower() in ('.sqlite3', '.zip'):
            snapshots.append(_inspect_file_snapshot(entry))

    snapshots.sort(key=lambda item: (item['created_at'], item['id']), reverse=True)
    return snapshots


def resolve_snapshot_path(snapshot_id: str, backup_root: str | Path | None = None) -> Path:
    """Safely resolve a snapshot ID inside BACKUP_ROOT without allowing path traversal."""
    if not snapshot_id or snapshot_id in ('.', '..'):
        raise ValidationError('Invalid backup identifier.')
    if '/' in snapshot_id or '\\' in snapshot_id or '\x00' in snapshot_id or Path(snapshot_id).name != snapshot_id:
        raise ValidationError('Invalid backup identifier.')

    root = get_backup_root(backup_root).resolve()
    target = (root / snapshot_id).resolve()
    if target.parent != root or not target.exists():
        raise ValidationError(f'Backup snapshot "{snapshot_id}" was not found.')
    if target.name.startswith('.') or target.name == 'backup_config.json':
        raise ValidationError('Invalid backup identifier.')
    return target


def delete_backup(snapshot_id: str, backup_root: str | Path | None = None) -> None:
    """Delete a backup snapshot directory or file inside BACKUP_ROOT and any linked media archive."""
    target = resolve_snapshot_path(snapshot_id, backup_root)
    snap_stem = target.name if target.is_dir() else target.stem
    media_backups_dir = target.parent / 'media_backups'
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    for suffix in ('.zip', '.zip.enc'):
        orphan = media_backups_dir / f'media_{snap_stem}{suffix}'
        if orphan.exists():
            orphan.unlink()
    write_backup_log(f'Deleted backup snapshot: {snapshot_id}')


def build_backup_zip_file(snapshot_id: str, backup_root: str | Path | None = None) -> Path:
    """Package a snapshot into a temporary .zip file for download (caller deletes file)."""
    target = resolve_snapshot_path(snapshot_id, backup_root)
    fd, tmp_zip = tempfile.mkstemp(prefix=f'{target.stem}_', suffix='.zip')
    os.close(fd)
    zip_path = Path(tmp_zip)

    if target.is_file() and target.suffix.lower() == '.zip':
        shutil.copy2(target, zip_path)
        return zip_path

    has_unencrypted_media_dir = target.is_dir() and (target / 'media').is_dir()
    with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        if target.is_file():
            zf.write(target, arcname='db.sqlite3')
        else:
            for root_dir, _, files in os.walk(target):
                root_path = Path(root_dir)
                for fname in files:
                    # Unencrypted snapshots store both media/ and media_<id>.zip;
                    # skip the nested plain media_*.zip in download bundles to avoid duplication.
                    if (
                        has_unencrypted_media_dir
                        and root_path == target
                        and fname.startswith('media_')
                        and fname.endswith('.zip')
                    ):
                        continue
                    full = root_path / fname
                    arc = full.relative_to(target)
                    zf.write(full, arcname=str(arc))
    return zip_path


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, 'r') as zf:
        for member in zf.infolist():
            member_path = Path(member.filename)
            if member_path.is_absolute() or '..' in member_path.parts:
                raise ValidationError(f'Unsafe archive path detected: {member.filename}')
            target = (dest_resolved / member_path).resolve()
            if target != dest_resolved and dest_resolved not in target.parents:
                raise ValidationError(f'Unsafe archive path detected: {member.filename}')
        zf.extractall(dest_resolved)


def _extract_media_from_archive(base: Path, stage_dir: Path) -> Path | None:
    media_dir = base / 'media'
    if media_dir.is_dir():
        return media_dir

    enc_zips = sorted(base.glob('media_*.zip.enc'))
    plain_zips = sorted(base.glob('media_*.zip'))
    zip_to_extract = None
    if enc_zips:
        zip_to_extract = stage_dir / 'staged_media.zip'
        decrypt_file_aes256(enc_zips[0], zip_to_extract)
    elif plain_zips:
        zip_to_extract = plain_zips[0]

    if zip_to_extract and zip_to_extract.exists():
        extract_root = stage_dir / 'media_extract'
        extract_root.mkdir(parents=True, exist_ok=True)
        _safe_extract_zip(zip_to_extract, extract_root)
        extracted_media = extract_root / 'media'
        return extracted_media if extracted_media.is_dir() else extract_root
    return None


def _locate_restore_payload(source_path: Path, stage_dir: Path) -> tuple[str, Path, Path | None]:
    """Stage backup contents into stage_dir and return (db_engine, db_file, media_dir_or_none)."""
    if not source_path.exists():
        raise ValidationError(f'Backup source not found: {source_path}')

    work_dir = source_path
    if source_path.is_file():
        lower_name = source_path.name.lower()
        suffix = source_path.suffix.lower()
        if suffix == '.zip':
            try:
                _safe_extract_zip(source_path, stage_dir)
            except zipfile.BadZipFile as exc:
                raise ValidationError('Uploaded/selected file is not a valid ZIP archive.') from exc
            work_dir = stage_dir
        elif lower_name.endswith('.dump.enc'):
            staged_dump = stage_dir / 'railway_inventory.dump'
            decrypt_file_aes256(source_path, staged_dump)
            return 'postgresql', staged_dump, None
        elif lower_name.endswith('.sqlite3.enc') or lower_name.endswith('.db.enc'):
            staged_db = stage_dir / 'db.sqlite3'
            decrypt_file_aes256(source_path, staged_db)
            return 'sqlite3', staged_db, None
        elif suffix in ('.sqlite3', '.db'):
            staged_db = stage_dir / 'db.sqlite3'
            shutil.copy2(source_path, staged_db)
            return 'sqlite3', staged_db, None
        elif suffix == '.dump':
            staged_dump = stage_dir / 'railway_inventory.dump'
            shutil.copy2(source_path, staged_dump)
            return 'postgresql', staged_dump, None
        else:
            raise ValidationError(f'Unsupported backup file type "{suffix}". Use a snapshot folder, .zip, .dump, .enc, or .sqlite3.')

    # Directory (or extracted archive root, handling single top-level subfolder if zipped with folder wrapper)
    candidates = [work_dir]
    subdirs = [p for p in work_dir.iterdir() if p.is_dir() and p.name != 'media']
    expected_top = (
        'db.sqlite3', 'db.sqlite3.enc', 'railway_inventory.dump', 'railway_inventory.dump.enc',
    )
    if len(subdirs) == 1 and not any((work_dir / n).exists() for n in expected_top):
        candidates.append(subdirs[0])

    for base in candidates:
        enc_dump = base / 'railway_inventory.dump.enc'
        if enc_dump.exists():
            staged_dump = stage_dir / 'railway_inventory.dump'
            decrypt_file_aes256(enc_dump, staged_dump)
            return 'postgresql', staged_dump, _extract_media_from_archive(base, stage_dir)
        dump_file = base / 'railway_inventory.dump'
        if dump_file.exists():
            return 'postgresql', dump_file, _extract_media_from_archive(base, stage_dir)
        enc_sqlite = base / 'db.sqlite3.enc'
        if enc_sqlite.exists():
            staged_db = stage_dir / 'staged_restore.sqlite3'
            decrypt_file_aes256(enc_sqlite, staged_db)
            return 'sqlite3', staged_db, _extract_media_from_archive(base, stage_dir)
        sqlite_file = base / 'db.sqlite3'
        if not sqlite_file.exists():
            sqlite_matches = list(base.glob('*.sqlite3'))
            if sqlite_matches:
                sqlite_file = sqlite_matches[0]
        if sqlite_file.exists():
            staged_db = stage_dir / 'staged_restore.sqlite3'
            shutil.copy2(sqlite_file, staged_db)
            return 'sqlite3', staged_db, _extract_media_from_archive(base, stage_dir)

    raise ValidationError('Backup does not contain a db.sqlite3 or railway_inventory.dump database file.')


def _restore_sqlite_file(staged_db: Path, db_cfg: dict) -> None:
    db_name = str(db_cfg.get('NAME', 'db.sqlite3'))
    if db_name.startswith('file:'):
        # Test/URI in-memory SQLite target
        src = _open_sqlite(staged_db, read_only=True)
        dst = _open_sqlite(db_name, read_only=False)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
            src.close()
        return

    live_db = Path(db_name)
    live_db.parent.mkdir(parents=True, exist_ok=True)
    connections.close_all()

    restored_via_api = False
    if live_db.exists():
        try:
            src = _open_sqlite(staged_db, read_only=True)
            dst = sqlite3.connect(str(live_db), timeout=30.0)
            try:
                with dst:
                    src.backup(dst)
                check = dst.execute('PRAGMA integrity_check;').fetchone()[0]
                if check != 'ok':
                    raise ValidationError(f'Restored database failed integrity check: {check}')
                restored_via_api = True
            finally:
                dst.close()
                src.close()
        except (sqlite3.Error, OSError):
            restored_via_api = False

    if not restored_via_api:
        for sidecar in ('', '-wal', '-shm', '-journal'):
            sidecar_path = Path(f'{live_db}{sidecar}')
            if sidecar_path.exists():
                sidecar_path.unlink()
        shutil.copy2(staged_db, live_db)
        post = inspect_sqlite_file(live_db, require_app_tables=True)
        if not post['integrity_ok']:
            raise ValidationError(f"Restored SQLite verification failed: {post['integrity_message']}")


def _restore_postgresql_dump(staged_dump: Path, db_cfg: dict) -> None:
    db_name = str(db_cfg.get('NAME') or 'railway_inventory')
    db_user = str(db_cfg.get('USER') or 'postgres')
    db_pass = str(db_cfg.get('PASSWORD') or '')
    db_host = str(db_cfg.get('HOST') or 'localhost')
    db_port = str(db_cfg.get('PORT') or '5432')

    pg_restore_bin = _resolve_pg_tool('pg_restore')
    connections.close_all()

    env = os.environ.copy()
    env['PGPASSWORD'] = db_pass
    cmd = [
        pg_restore_bin,
        '-U',
        db_user,
        '-h',
        db_host,
        '-p',
        db_port,
        '-d',
        db_name,
        '--clean',
        '--if-exists',
        '--no-owner',
        '--no-privileges',
        '-v',
        str(staged_dump),
    ]
    proc = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        creationflags=_win_creation_flags(),
        check=False,
    )
    if proc.returncode != 0:
        raise ValidationError(f'pg_restore failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}')


def _restore_media_dir(staged_media: Path | None) -> int:
    if staged_media is None or not staged_media.exists():
        return 0
    media_root = Path(getattr(settings, 'MEDIA_ROOT', Path(settings.BASE_DIR) / 'media'))
    media_root.mkdir(parents=True, exist_ok=True)
    restored_files = 0
    for root_dir, _, files in os.walk(staged_media):
        root_path = Path(root_dir)
        rel = root_path.relative_to(staged_media)
        dest_dir = media_root / rel
        dest_dir.mkdir(parents=True, exist_ok=True)
        for fname in files:
            shutil.copy2(root_path / fname, dest_dir / fname)
            restored_files += 1
    return restored_files


def _can_create_safety_backup(db_engine: str, db_cfg: dict) -> bool:
    if db_engine == 'postgresql':
        return True
    db_name = str(db_cfg.get('NAME', 'db.sqlite3'))
    if db_name.startswith('file:'):
        return True
    live_path = Path(db_name)
    if not live_path.exists():
        return False
    return inspect_sqlite_file(live_path, require_app_tables=False)['integrity_ok']


def restore_backup(
    source: str | Path,
    backup_root: str | Path | None = None,
    create_safety_backup: bool = True,
    restored_by: str = 'system',
    run_migrations: bool = True,
) -> dict:
    """Validate and restore database + media from a snapshot ID, 'latest', folder, .zip, or .sqlite3."""
    root = get_backup_root(backup_root)

    source_str = str(source).strip()
    if source_str.lower() == 'latest':
        valid_snapshots = [s for s in list_backups(root) if s['integrity_ok']]
        if not valid_snapshots:
            raise ValidationError('No valid backup snapshots found in backups directory.')
        source_path = Path(valid_snapshots[0]['path'])
        source_label = valid_snapshots[0]['id']
    elif Path(source_str).exists():
        source_path = Path(source_str).resolve()
        source_label = source_path.name
    else:
        source_path = resolve_snapshot_path(source_str, root)
        source_label = source_path.name

    with tempfile.TemporaryDirectory(prefix='.tmp_restore_') as tmp_dir:
        stage_dir = Path(tmp_dir)
        payload_engine, payload_db, staged_media = _locate_restore_payload(source_path, stage_dir)

        live_engine, db_cfg = _db_settings()
        if payload_engine != live_engine:
            raise ValidationError(
                f'Backup engine ({payload_engine}) does not match active database engine ({live_engine}).'
            )

        if payload_engine == 'sqlite3':
            validation = inspect_sqlite_file(payload_db, require_app_tables=True)
            if not validation['integrity_ok']:
                raise ValidationError(validation['integrity_message'])
            restored_counts = validation['record_counts']
        else:
            _verify_pg_dump_archive(payload_db)
            restored_counts = {}

        safety_snapshot_id = None
        if create_safety_backup and _can_create_safety_backup(live_engine, db_cfg):
            safety_meta = create_backup(
                backup_type='PRE_RESTORE',
                backup_root=root,
                created_by=restored_by,
                notes=f'Automatic pre-restore snapshot before restoring {source_label}',
            )
            safety_snapshot_id = safety_meta['backup_id']

        with _backup_lock(root):
            if payload_engine == 'sqlite3':
                _restore_sqlite_file(payload_db, db_cfg)
            else:
                _restore_postgresql_dump(payload_db, db_cfg)
                restored_counts, _ = _get_pg_summary_counts(db_cfg)

            restored_media_count = _restore_media_dir(staged_media)

        if not str(db_cfg.get('NAME', '')).startswith('file:'):
            connections.close_all()
        if run_migrations:
            call_command('migrate', '--noinput', verbosity=0)

        from django.core.cache import cache
        from inventory.utils import invalidate_dashboard_cache
        invalidate_dashboard_cache()
        cache.delete('system_items_per_page_v1')

        now_iso = timezone.localtime().isoformat()
        save_backup_config(
            {
                'last_restore_at': now_iso,
                'last_restore_source': source_label,
            },
            root,
        )
        write_backup_log(
            f'Restored database from {source_label} (by={restored_by}, safety={safety_snapshot_id or "none"})'
        )
        return {
            'source': source_label,
            'safety_snapshot_id': safety_snapshot_id,
            'restored_media_files': restored_media_count,
            'record_counts': restored_counts,
            'restored_at': now_iso,
        }


def get_windows_scheduler_status(task_name: str = 'MPLS_NOC_IMS_Weekly_Backup') -> dict:
    """Query Windows Task Scheduler status for the weekly backup task without failing on non-Windows."""
    if os.name != 'nt':
        return {'supported': False, 'registered': False, 'detail': 'Windows Task Scheduler not applicable on this OS.'}

    ps_cmd = (
        f"$t = Get-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue; "
        "if ($null -eq $t) { Write-Output 'NOT_FOUND' } else { "
        "$i = Get-ScheduledTaskInfo -TaskName $t.TaskName -ErrorAction SilentlyContinue; "
        "$tr = $t.Triggers | Select-Object -First 1; "
        "$obj = [ordered]@{ state=[string]$t.State; next_run=[string]$i.NextRunTime; "
        "last_run=[string]$i.LastRunTime; last_result=$i.LastTaskResult; "
        "days=($tr.DaysOfWeek -join ','); start_boundary=[string]$tr.StartBoundary }; "
        "$obj | ConvertTo-Json -Compress }"
    )
    try:
        proc = subprocess.run(
            ['powershell.exe', '-NoProfile', '-Command', ps_cmd],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=_win_creation_flags(),
            check=False,
        )
        out = (proc.stdout or '').strip()
        if proc.returncode != 0 or not out or out == 'NOT_FOUND':
            return {'supported': True, 'registered': False, 'task_name': task_name, 'detail': 'Not registered yet'}
        data = json.loads(out)
        return {
            'supported': True,
            'registered': True,
            'task_name': task_name,
            'state': data.get('state', 'Unknown'),
            'next_run': data.get('next_run', ''),
            'last_run': data.get('last_run', ''),
            'last_result': data.get('last_result'),
            'days': data.get('days', ''),
        }
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return {'supported': True, 'registered': False, 'task_name': task_name, 'detail': str(exc)}


def register_windows_scheduler_task(
    day_of_week: str = 'Sunday',
    start_time: str = '23:00',
    keep_count: int = 12,
    backup_root: str | Path | None = None,
) -> tuple[bool, str]:
    """Run scripts/setup_weekly_scheduler.ps1 to register or update the Windows weekly task."""
    if os.name != 'nt':
        return False, 'Windows Task Scheduler registration is only supported on Windows.'
    if day_of_week not in DAY_NAME_TO_INDEX:
        return False, f'Invalid day of week: {day_of_week}'
    if not re.match(r'^\d{2}:\d{2}$', start_time):
        return False, f'Invalid time format: {start_time}'

    script_path = Path(settings.BASE_DIR) / 'scripts' / 'setup_weekly_scheduler.ps1'
    if not script_path.exists():
        return False, f'Scheduler script missing at {script_path}'

    root = get_backup_root(backup_root)
    cmd = [
        'powershell.exe',
        '-NoProfile',
        '-ExecutionPolicy',
        'Bypass',
        '-File',
        str(script_path),
        '-BackupRoot',
        str(root),
        '-DayOfWeek',
        day_of_week,
        '-StartTime',
        start_time,
        '-KeepCount',
        str(int(keep_count)),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=_win_creation_flags(),
            check=False,
        )
        output = (proc.stdout or '').strip() or (proc.stderr or '').strip()
        if proc.returncode == 0:
            write_backup_log(f'Updated Windows Task Scheduler ({day_of_week} at {start_time})')
            return True, output or 'Windows weekly task registered successfully.'
        return False, output or f'Task registration exited with code {proc.returncode}'
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
