"""
Atomic SQLite online backup helper with built-in PRAGMA integrity verification.
Usage: python sqlite_online_backup.py <source_db> <destination_db>
"""
import sqlite3
import sys


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: sqlite_online_backup.py <src_db> <dst_db>", file=sys.stderr)
        return 1

    src_path, dst_path = sys.argv[1], sys.argv[2]
    src = sqlite3.connect(src_path, timeout=30.0)
    dst = sqlite3.connect(dst_path)
    try:
        with dst:
            src.backup(dst)
        check = dst.execute("PRAGMA integrity_check;").fetchone()[0]
        if check != "ok":
            print(f"SQLite integrity check failed: {check}", file=sys.stderr)
            return 2
    finally:
        dst.close()
        src.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
