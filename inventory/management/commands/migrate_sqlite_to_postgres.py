"""Safe, idempotent read-only SQLite -> PostgreSQL data migrator preserving IDs, timestamps, FKs, and sequences."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, models, transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from psycopg.types.json import Jsonb


def _topological_models() -> list[type[models.Model]]:
    """Return concrete managed Django models in FK topological creation order."""
    all_models = [
        m for m in apps.get_models(include_auto_created=True)
        if not m._meta.proxy and m._meta.managed
    ]
    by_table = {m._meta.db_table: m for m in all_models}
    deps: dict[str, set[str]] = defaultdict(set)
    for model in all_models:
        tbl = model._meta.db_table
        for field in model._meta.concrete_fields:
            if field.is_relation and field.related_model:
                rel_tbl = field.related_model._meta.db_table
                if rel_tbl != tbl and rel_tbl in by_table:
                    deps[tbl].add(rel_tbl)

    ordered: list[type[models.Model]] = []
    remaining = set(by_table.keys())
    while remaining:
        ready = sorted(t for t in remaining if not (deps[t] & remaining))
        if not ready:
            # Break any cycle deterministically (self-FKs already excluded above)
            ready = [sorted(remaining)[0]]
        for t in ready:
            ordered.append(by_table[t])
            remaining.remove(t)
    return ordered


def _convert_sqlite_value(field: models.Field, val):
    """Convert raw SQLite cell value into PostgreSQL-compatible Python parameter."""
    if val is None:
        return None
    if isinstance(field, models.BooleanField):
        if isinstance(val, bool):
            return val
        return bool(int(val))
    if isinstance(field, models.DateTimeField):
        if isinstance(val, str):
            dt = parse_datetime(val)
            if dt is None:
                return val
            if settings.USE_TZ and timezone.is_naive(dt):
                dt = timezone.make_aware(dt, timezone.get_current_timezone())
            return dt
        return val
    if isinstance(field, models.DateField) and not isinstance(field, models.DateTimeField):
        if isinstance(val, str):
            d = parse_date(val)
            return d if d is not None else val
        return val
    if isinstance(field, models.DecimalField):
        return Decimal(str(val))
    if isinstance(field, models.JSONField):
        if isinstance(val, str):
            try:
                return Jsonb(json.loads(val))
            except json.JSONDecodeError:
                return val
        return Jsonb(val)
    if isinstance(field, (models.IntegerField, models.AutoField, models.BigAutoField)):
        return int(val)
    if field.is_relation and field.target_field is not None:
        return _convert_sqlite_value(field.target_field, val)
    return val


def _seed_sequence_counters(cursor) -> dict[str, int]:
    """Populate SequenceCounter rows from the highest numeric suffixes in PostgreSQL."""
    specs = [
        ('inventory.inventoryitem:inventory_id:INV', 'INV', 'inventory_inventoryitem', 'inventory_id'),
        ('inventory.stockledger:ledger_id:LED', 'LED', 'inventory_stockledger', 'ledger_id'),
        ('outgoing.outgoingissue:transaction_id:OUT', 'OUT', 'outgoing_outgoingissue', 'transaction_id'),
        ('inward.inwardreceipt:transaction_id:INW', 'INW', 'inward_inwardreceipt', 'transaction_id'),
        ('returns.returnedfaultyitem:transaction_id:RET', 'RET', 'returns_returnedfaultyitem', 'transaction_id'),
        ('transfers.interdivisiontransfer:transfer_id:TRF', 'TRF', 'transfers_interdivisiontransfer', 'transfer_id'),
        ('reports.generatedreport:report_code:RPT', 'RPT', 'reports_generatedreport', 'report_code'),
        ('imports_exports.excelimportlog:batch_id:IMP', 'IMP', 'imports_exports_excelimportlog', 'batch_id'),
    ]
    seeded = {}
    for seq_key, prefix, table, col in specs:
        cursor.execute(f'SELECT "{col}" FROM "{table}" WHERE "{col}" LIKE %s;', [f'{prefix}-%'])
        max_num = 0
        for (code_val,) in cursor.fetchall():
            try:
                num = int(str(code_val).rsplit('-', 1)[-1])
                if num > max_num:
                    max_num = num
            except (ValueError, IndexError):
                continue
        if max_num > 0:
            cursor.execute(
                '''
                INSERT INTO "inventory_sequencecounter" ("sequence_key", "last_value", "updated_at")
                VALUES (%s, %s, NOW())
                ON CONFLICT ("sequence_key") DO UPDATE SET
                    "last_value" = GREATEST("inventory_sequencecounter"."last_value", EXCLUDED."last_value"),
                    "updated_at" = NOW();
                ''',
                [seq_key, max_num],
            )
        seeded[seq_key] = max_num
    cursor.execute(
        'SELECT setval(pg_get_serial_sequence(%s, %s), COALESCE(MAX("id"), 1), MAX("id") IS NOT NULL) FROM "inventory_sequencecounter";',
        ['inventory_sequencecounter', 'id'],
    )
    return seeded


class Command(BaseCommand):
    help = 'Migrate all data from read-only db.sqlite3 to the active PostgreSQL database cleanly.'
    requires_migrations_checks = True

    def add_arguments(self, parser):
        parser.add_argument(
            '--sqlite-path',
            default=str(Path(settings.BASE_DIR) / 'db.sqlite3'),
            help='Path to source SQLite database file (opened strictly read-only).',
        )
        parser.add_argument(
            '--reset-target',
            action='store_true',
            help='Truncate existing application data tables on PostgreSQL before loading SQLite rows.',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=1000,
            help='Insert batch size (default: 1000).',
        )

    def handle(self, *args, **options):
        if connection.vendor != 'postgresql':
            raise CommandError(
                f'Active database engine is "{connection.vendor}". Point Django settings/environment to PostgreSQL first.'
            )

        sqlite_path = Path(options['sqlite_path']).resolve()
        if not sqlite_path.exists() or not sqlite_path.is_file():
            raise CommandError(f'Source SQLite file not found: {sqlite_path}')

        uri = sqlite_path.as_uri() + '?mode=ro'
        src = sqlite3.connect(uri, uri=True, timeout=15.0)
        src.row_factory = sqlite3.Row
        try:
            chk = src.execute('PRAGMA integrity_check;').fetchone()
            if not chk or chk[0] != 'ok':
                raise CommandError(f'Source SQLite integrity check failed: {chk}')

            src_tables = {
                r[0]
                for r in src.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }

            ordered_models = _topological_models()
            # Keep django_migrations managed by migrate; remap django_content_type & auth_permission by natural key
            skip_direct_copy = {'django_migrations', 'django_content_type', 'auth_permission'}
            target_models = [m for m in ordered_models if m._meta.db_table not in skip_direct_copy]

            with transaction.atomic():
                with connection.cursor() as cur:
                    # Build SQLite -> PG ID remapping for ContentType and Permission
                    ct_id_map: dict[int, int] = {}
                    if 'django_content_type' in src_tables:
                        cur.execute('SELECT id, app_label, model FROM django_content_type;')
                        pg_cts = {(app, mdl): cid for cid, app, mdl in cur.fetchall()}
                        for row in src.execute('SELECT id, app_label, model FROM django_content_type;').fetchall():
                            pg_cid = pg_cts.get((row['app_label'], row['model']))
                            if pg_cid is not None:
                                ct_id_map[int(row['id'])] = int(pg_cid)

                    perm_id_map: dict[int, int] = {}
                    if 'auth_permission' in src_tables:
                        cur.execute('SELECT id, content_type_id, codename FROM auth_permission;')
                        pg_perms = {(cid, code): pid for pid, cid, code in cur.fetchall()}
                        for row in src.execute('SELECT id, content_type_id, codename FROM auth_permission;').fetchall():
                            mapped_ct = ct_id_map.get(int(row['content_type_id']))
                            if mapped_ct is not None:
                                pg_pid = pg_perms.get((mapped_ct, row['codename']))
                                if pg_pid is not None:
                                    perm_id_map[int(row['id'])] = int(pg_pid)

                    # Guard against non-empty target unless --reset-target was explicitly requested
                    existing_nonempty = []
                    for mdl in target_models:
                        tbl = mdl._meta.db_table
                        if tbl not in src_tables:
                            continue
                        cur.execute(f'SELECT COUNT(*) FROM "{tbl}";')
                        cnt = int(cur.fetchone()[0])
                        if cnt > 0:
                            existing_nonempty.append((tbl, cnt))

                    if existing_nonempty and not options['reset_target']:
                        summary = ', '.join(f'{t}={c}' for t, c in existing_nonempty[:6])
                        raise CommandError(
                            f'Target PostgreSQL database is not empty ({summary}). '
                            'Pass --reset-target explicitly if migrating into a clean/reset database.'
                        )

                    if existing_nonempty and options['reset_target']:
                        for mdl in reversed(target_models):
                            tbl = mdl._meta.db_table
                            cur.execute(f'TRUNCATE TABLE "{tbl}" RESTART IDENTITY CASCADE;')

                    migrated_counts: dict[str, int] = {}
                    batch_size = max(100, int(options['batch_size']))
                    for mdl in target_models:
                        tbl = mdl._meta.db_table
                        if tbl not in src_tables:
                            migrated_counts[tbl] = 0
                            continue

                        src_cols = {
                            info[1] for info in src.execute(f'PRAGMA table_info("{tbl}");').fetchall()
                        }
                        fields = [f for f in mdl._meta.concrete_fields if f.column in src_cols]
                        if not fields:
                            migrated_counts[tbl] = 0
                            continue

                        col_names = [f.column for f in fields]
                        select_sql = f'SELECT {", ".join(f"""\"{c}\"""" for c in col_names)} FROM "{tbl}" ORDER BY 1;'
                        insert_cols = ', '.join(f'"{c}"' for c in col_names)
                        placeholders = ', '.join(['%s'] * len(col_names))
                        insert_sql = f'INSERT INTO "{tbl}" ({insert_cols}) VALUES ({placeholders});'

                        src_cur = src.execute(select_sql)
                        total_inserted = 0
                        while True:
                            raw_batch = src_cur.fetchmany(batch_size)
                            if not raw_batch:
                                break
                            param_rows = []
                            for r in raw_batch:
                                converted_row = []
                                for idx, field in enumerate(fields):
                                    val = r[idx]
                                    if val is not None and field.is_relation and field.related_model is not None:
                                        rel_tbl = field.related_model._meta.db_table
                                        if rel_tbl == 'django_content_type':
                                            val = ct_id_map.get(int(val), val)
                                        elif rel_tbl == 'auth_permission':
                                            val = perm_id_map.get(int(val), val)
                                    converted_row.append(_convert_sqlite_value(field, val))
                                param_rows.append(converted_row)
                            cur.executemany(insert_sql, param_rows)
                            total_inserted += len(param_rows)

                        migrated_counts[tbl] = total_inserted

                    seeded_counters = _seed_sequence_counters(cur)
                    seq_reset = {}
                    for mdl in target_models:
                        tbl = mdl._meta.db_table
                        pk = mdl._meta.pk
                        if isinstance(pk, (models.AutoField, models.BigAutoField)):
                            pk_col = pk.column
                            cur.execute(
                                f'SELECT setval(pg_get_serial_sequence(%s, %s), COALESCE(MAX("{pk_col}"), 1), MAX("{pk_col}") IS NOT NULL) FROM "{tbl}";',
                                [tbl, pk_col],
                            )
                            seq_reset[tbl] = int(cur.fetchone()[0])

            self.stdout.write(self.style.SUCCESS(f'SQLite -> PostgreSQL migration completed for {sum(migrated_counts.values())} rows across {len(migrated_counts)} tables.'))
            for tbl, count in sorted(migrated_counts.items()):
                if count > 0:
                    self.stdout.write(f'  {tbl:<36} : {count}')
            self.stdout.write(f'Seeded SequenceCounter keys: {seeded_counters}')
            self.stdout.write(f'Reset {len(seq_reset)} PostgreSQL sequences.')
        finally:
            src.close()
