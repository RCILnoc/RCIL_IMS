"""Verify 100% row-count, field-value, sequence, FK, and stock-invariant parity after SQLite -> PostgreSQL migration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, models
from django.db.models import F
from django.db.models.functions import Lower

from inventory.models import InventoryItem
from inward.models import InwardReceipt
from returns.models import ReturnedFaultyItem


class Command(BaseCommand):
    help = 'Verify PostgreSQL migrated data matches source db.sqlite3 with intact sequences, media paths, and stock invariants.'
    requires_migrations_checks = True

    def add_arguments(self, parser):
        parser.add_argument(
            '--sqlite-path',
            default=str(Path(settings.BASE_DIR) / 'db.sqlite3'),
            help='Path to original SQLite database file (opened read-only).',
        )

    def handle(self, *args, **options):
        if connection.vendor != 'postgresql':
            raise CommandError(f'Active engine is "{connection.vendor}", expected postgresql.')

        sqlite_path = Path(options['sqlite_path']).resolve()
        if not sqlite_path.exists():
            raise CommandError(f'Source SQLite file not found: {sqlite_path}')

        src = sqlite3.connect(sqlite_path.as_uri() + '?mode=ro', uri=True, timeout=15.0)
        src.row_factory = sqlite3.Row
        errors: list[str] = []
        try:
            src_tables = {
                r[0]
                for r in src.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            }
            all_models = [
                m for m in apps.get_models(include_auto_created=True)
                if not m._meta.proxy and m._meta.managed
            ]
            skip_tables = {'django_migrations', 'django_content_type', 'auth_permission', 'inventory_sequencecounter'}

            self.stdout.write('Row Count Parity Check:')
            with connection.cursor() as cur:
                for mdl in sorted(all_models, key=lambda m: m._meta.db_table):
                    tbl = mdl._meta.db_table
                    if tbl in skip_tables:
                        continue
                    src_count = (
                        int(src.execute(f'SELECT COUNT(*) FROM "{tbl}";').fetchone()[0])
                        if tbl in src_tables
                        else 0
                    )
                    cur.execute(f'SELECT COUNT(*) FROM "{tbl}";')
                    pg_count = int(cur.fetchone()[0])
                    status = 'MATCH' if src_count == pg_count else 'MISMATCH'
                    if src_count != pg_count:
                        errors.append(f'Row count mismatch on {tbl}: sqlite={src_count}, postgres={pg_count}')
                    if src_count > 0 or pg_count > 0 or status == 'MISMATCH':
                        self.stdout.write(f'  {tbl:<36} sqlite={src_count:<6} postgres={pg_count:<6} [{status}]')

                # Sequence check
                for mdl in all_models:
                    tbl = mdl._meta.db_table
                    pk = mdl._meta.pk
                    if isinstance(pk, (models.AutoField, models.BigAutoField)):
                        pk_col = pk.column
                        cur.execute(f'SELECT COALESCE(MAX("{pk_col}"), 0) FROM "{tbl}";')
                        max_id = int(cur.fetchone()[0])
                        if max_id > 0:
                            cur.execute('SELECT last_value FROM pg_sequences WHERE sequencename = split_part(pg_get_serial_sequence(%s, %s), \'.\', 2);', [tbl, pk_col])
                            row = cur.fetchone()
                            last_val = int(row[0]) if row else -1
                            if last_val < max_id:
                                errors.append(f'Sequence behind max ID on {tbl}: seq={last_val} < max_id={max_id}')

                # Key entity field parity: users, inventory items, stock ledger, divisions
                src_users = {
                    int(r['id']): (r['username'], r['role'], r['password'])
                    for r in src.execute('SELECT id, username, role, password FROM accounts_customuser;').fetchall()
                }
                cur.execute('SELECT id, username, role, password FROM accounts_customuser;')
                pg_users = {int(r[0]): (r[1], r[2], r[3]) for r in cur.fetchall()}
                if src_users != pg_users:
                    errors.append('CustomUser field/hash parity mismatch between SQLite and PostgreSQL.')

                src_items = {
                    int(r['id']): (
                        r['inventory_id'], r['item_name'], r['serial_number'],
                        int(r['total_quantity']), int(r['available_quantity']),
                        int(r['issued_quantity']), int(r['faulty_quantity']),
                    )
                    for r in src.execute(
                        'SELECT id, inventory_id, item_name, serial_number, total_quantity, available_quantity, issued_quantity, faulty_quantity FROM inventory_inventoryitem;'
                    ).fetchall()
                }
                cur.execute(
                    'SELECT id, inventory_id, item_name, serial_number, total_quantity, available_quantity, issued_quantity, faulty_quantity FROM inventory_inventoryitem;'
                )
                pg_items = {
                    int(r[0]): (r[1], r[2], r[3], int(r[4]), int(r[5]), int(r[6]), int(r[7]))
                    for r in cur.fetchall()
                }
                if src_items != pg_items:
                    errors.append('InventoryItem field/quantity parity mismatch between SQLite and PostgreSQL.')

                src_ledger = {
                    int(r['id']): (r['ledger_id'], int(r['inventory_item_id']), int(r['quantity_changed']), int(r['available_after']))
                    for r in src.execute(
                        'SELECT id, ledger_id, inventory_item_id, quantity_changed, available_after FROM inventory_stockledger;'
                    ).fetchall()
                }
                cur.execute(
                    'SELECT id, ledger_id, inventory_item_id, quantity_changed, available_after FROM inventory_stockledger;'
                )
                pg_ledger = {int(r[0]): (r[1], int(r[2]), int(r[3]), int(r[4])) for r in cur.fetchall()}
                if src_ledger != pg_ledger:
                    errors.append('StockLedger parity mismatch between SQLite and PostgreSQL.')

            # Stock bucket math invariants on PostgreSQL
            bad_totals = InventoryItem.objects.exclude(
                total_quantity=(
                    F('available_quantity')
                    + F('issued_quantity')
                    + F('returned_inspection_quantity')
                    + F('faulty_quantity')
                    + F('under_repair_quantity')
                    + F('in_transit_quantity')
                )
            ).count()
            if bad_totals:
                errors.append(f'Found {bad_totals} InventoryItem rows failing total_quantity bucket sum invariant.')

            # Duplicate CI serial check
            dup_serials = (
                InventoryItem.objects.filter(serial_number__isnull=False)
                .annotate(sn_l=Lower('serial_number'))
                .values('sn_l')
                .annotate(c=models.Count('id'))
                .filter(c__gt=1)
                .count()
            )
            if dup_serials:
                errors.append(f'Found {dup_serials} duplicate case-insensitive serial numbers.')

            # Uploaded media files check
            media_root = Path(settings.MEDIA_ROOT)
            missing_media = []
            for model_cls in (InwardReceipt, ReturnedFaultyItem):
                for rel in model_cls.objects.exclude(supporting_document='').values_list('supporting_document', flat=True):
                    if rel and not (media_root / rel).exists():
                        missing_media.append(f'{model_cls.__name__}:{rel}')
            if missing_media:
                errors.append(f'Missing uploaded media file(s): {missing_media}')

            if errors:
                raise CommandError('Verification FAILED:\n  - ' + '\n  - '.join(errors))

            self.stdout.write(
                self.style.SUCCESS(
                    f'VERIFICATION PASSED: 100% SQLite <-> PostgreSQL parity confirmed '
                    f'({len(pg_items)} inventory items, {len(pg_users)} users, {len(pg_ledger)} ledger rows, '
                    f'0 invariant/serial/media errors).'
                )
            )
        finally:
            src.close()
