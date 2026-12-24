#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def _ensure_local_postgres_running():
    """Start the local user-space PostgreSQL 17 cluster automatically if unreachable on loopback."""
    if os.environ.get('RUN_MAIN') == 'true':
        return
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd in ('', 'help', '--help', '-h', '--version', 'makemigrations', 'collectstatic'):
        return

    from pathlib import Path
    import socket
    import subprocess
    import time

    env_path = Path(__file__).resolve().parent / '.env'
    env_vals = {}
    if env_path.exists():
        for raw_line in env_path.read_text(encoding='utf-8', errors='ignore').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            env_vals[k.strip()] = v.strip()

    db_engine = (os.getenv('DB_ENGINE') or env_vals.get('DB_ENGINE', 'sqlite3')).strip().lower()
    db_host = (os.getenv('DB_HOST') or env_vals.get('DB_HOST', '127.0.0.1')).strip()
    try:
        db_port = int(os.getenv('DB_PORT') or env_vals.get('DB_PORT', '5432'))
    except ValueError:
        db_port = 5432

    if db_engine != 'postgresql' or db_host not in ('127.0.0.1', 'localhost'):
        return

    try:
        with socket.create_connection((db_host, db_port), timeout=0.3):
            return
    except OSError:
        pass

    daemon_script = Path(r'C:\Users\NOC-IT\PostgreSQL\start_pg_daemon.pyw')
    if os.name == 'nt' and daemon_script.exists():
        sys.stderr.write('[MPLS NOC IMS] Local PostgreSQL 17 was stopped; starting cluster...\n')
        win_flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
        # Trigger Task Scheduler so postgres survives outside any temporary console job object
        subprocess.run(
            ['powershell.exe', '-NoProfile', '-WindowStyle', 'Hidden', '-Command', "Start-ScheduledTask -TaskName 'MPLS_NOC_IMS_PostgreSQL_17' -ErrorAction SilentlyContinue"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=win_flags,
            check=False,
        )
        for _ in range(20):
            try:
                with socket.create_connection((db_host, db_port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.5)
        # Direct fallback via pythonw detached launcher if scheduled task unavailable
        pythonw_exe = Path(sys.executable).with_name('pythonw.exe')
        if not pythonw_exe.exists():
            pythonw_exe = Path(r'C:\Users\NOC-IT\AppData\Local\Programs\Python\Python314\pythonw.exe')
        if pythonw_exe.exists():
            subprocess.run([str(pythonw_exe), str(daemon_script)], creationflags=win_flags, check=False)


def main():
    """Run administrative tasks."""
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    _ensure_local_postgres_running()
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
