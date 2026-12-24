import io
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection, connections
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.backup_service import (
    build_backup_zip_file,
    create_backup,
    delete_backup,
    get_backup_config,
    get_schedule_status,
    inspect_sqlite_file,
    list_backups,
    restore_backup,
    run_scheduled_weekly_backup_if_due,
    save_backup_config,
)
from accounts.models import CustomUser
from departments.models import Department
from divisions.models import Division
from inventory.models import InventoryItem, ItemCategory, StockLedger
from inventory.services import create_inventory_item_with_stock
from railway_lines.models import RailwayLine, StorageLocation


class WeeklyBackupAndRestoreTests(TransactionTestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.backup_root = self.tmp_path / 'backups'
        self.media_root = self.tmp_path / 'media'
        self.backup_root.mkdir(parents=True, exist_ok=True)
        self.media_root.mkdir(parents=True, exist_ok=True)

        self.override = override_settings(
            BACKUP_ROOT=self.backup_root,
            MEDIA_ROOT=self.media_root,
            BACKUP_ENCRYPTION_KEY='',
        )
        self.override.enable()

        self.admin = CustomUser.objects.create_user(
            username='backupadmin',
            password='Password123!',
            role=CustomUser.Role.ADMIN,
            employee_id='ADM-BK-1',
        )
        self.viewer = CustomUser.objects.create_user(
            username='backupviewer',
            password='Password123!',
            role=CustomUser.Role.VIEWER,
            employee_id='VW-BK-1',
        )
        div = Division.objects.create(
            division_name='Central Division',
            division_code='CR-CSTM',
            railway_zone='Central Railway',
            location='Mumbai',
            in_charge='Controller',
        )
        dept = Department.objects.create(
            division=div,
            department_name='Telecom',
            department_code='TEL',
            in_charge='Head',
        )
        line = RailwayLine.objects.create(
            division=div,
            department=dept,
            line_name='Mumbai - Pune',
            line_code='MUM-PUNE',
            station_location='Kalyan',
        )
        store = StorageLocation.objects.create(
            division=div,
            department=dept,
            name='Kalyan NOC Store',
            code='KYN-S1',
        )
        cat = ItemCategory.objects.create(name='MPLS Routers', code='MPLS-RTR')
        self.item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Core Router MX480',
                category=cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                part_number='MX480-AC',
                minimum_stock_level=2,
                division=div,
                department=dept,
                railway_line=line,
                storage_location=store,
            ),
            initial_quantity=10,
            user=self.admin,
        )

        # Sample media upload to verify media backup & restore
        upload_dir = self.media_root / 'docs'
        upload_dir.mkdir(parents=True, exist_ok=True)
        (upload_dir / 'handover_note.txt').write_text('NOC Handover Evidence', encoding='utf-8')

    def tearDown(self):
        self.override.disable()
        self.tmp_dir.cleanup()
        super().tearDown()

    def test_rbac_blocks_anonymous_and_viewer_and_allows_admin(self):
        anon = Client()
        self.assertEqual(anon.get(reverse('accounts:backup_dashboard')).status_code, 302)

        viewer_client = Client()
        viewer_client.force_login(self.viewer)
        self.assertEqual(viewer_client.get(reverse('accounts:backup_dashboard')).status_code, 403)
        self.assertEqual(viewer_client.post(reverse('accounts:backup_create')).status_code, 403)
        self.assertEqual(viewer_client.post(reverse('accounts:backup_schedule_update')).status_code, 403)
        self.assertEqual(viewer_client.post(reverse('accounts:backup_upload_restore')).status_code, 403)

        admin_client = Client()
        admin_client.force_login(self.admin)
        resp = admin_client.get(reverse('accounts:backup_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Weekly Backup &amp; Disaster Recovery')
        self.assertContains(resp, 'How to Restore If Your Data Is Erased')

    def test_create_list_download_zip_prune_and_delete_backups(self):
        expected_db_name = 'railway_inventory.dump' if connection.vendor == 'postgresql' else 'db.sqlite3'
        meta1 = create_backup(backup_type='WEEKLY', keep_count=2, created_by='test')
        snap1_dir = Path(meta1['path'])
        self.assertTrue((snap1_dir / expected_db_name).exists())
        self.assertTrue((snap1_dir / 'manifest.json').exists())
        self.assertTrue((snap1_dir / 'RESTORE_NOTES.txt').exists())
        self.assertTrue((snap1_dir / 'media' / 'docs' / 'handover_note.txt').exists())
        self.assertEqual(meta1['record_counts']['items'], 1)
        self.assertEqual(meta1['record_counts']['users'], 2)

        # Retention pruning keeps only latest 2 weekly snapshots
        meta2 = create_backup(backup_type='WEEKLY', keep_count=2, created_by='test')
        meta3 = create_backup(backup_type='WEEKLY', keep_count=2, created_by='test')
        snapshots = list_backups(self.backup_root)
        weekly_ids = [s['id'] for s in snapshots if s['backup_type'] == 'WEEKLY']
        self.assertEqual(len(weekly_ids), 2)
        self.assertIn(meta2['backup_id'], weekly_ids)
        self.assertIn(meta3['backup_id'], weekly_ids)
        self.assertNotIn(meta1['backup_id'], weekly_ids)

        # Download ZIP bundle via helper and HTTP view
        zip_path = build_backup_zip_file(meta3['backup_id'], self.backup_root)
        try:
            with zipfile.ZipFile(zip_path, 'r') as zf:
                names = set(zf.namelist())
                self.assertIn(expected_db_name, names)
                self.assertIn('manifest.json', names)
                self.assertIn('media/docs/handover_note.txt', names)
        finally:
            zip_path.unlink(missing_ok=True)

        admin_client = Client()
        admin_client.force_login(self.admin)
        dl_resp = admin_client.get(reverse('accounts:backup_download', args=[meta3['backup_id']]))
        self.assertEqual(dl_resp.status_code, 200)
        dl_bytes = b''.join(dl_resp.streaming_content)
        with zipfile.ZipFile(io.BytesIO(dl_bytes), 'r') as zf:
            self.assertIn(expected_db_name, zf.namelist())

        # Path traversal is rejected
        with self.assertRaises(ValidationError):
            delete_backup('../evil', self.backup_root)

        # Valid delete works
        del_resp = admin_client.post(reverse('accounts:backup_delete', args=[meta2['backup_id']]))
        self.assertEqual(del_resp.status_code, 302)
        self.assertFalse((self.backup_root / meta2['backup_id']).exists())

    def test_weekly_schedule_window_and_auto_catchup(self):
        tz = timezone.get_current_timezone()
        # Schedule configured on Mon Dec 7 at 10:00 for Sunday 23:00
        save_backup_config(
            {
                'enabled': True,
                'day_of_week': 'Sunday',
                'time': '23:00',
                'keep_count': 12,
                'schedule_updated_at': timezone.make_aware(datetime(2026, 12, 7, 10, 0), tz).isoformat(),
                'last_auto_backup_at': None,
            },
            self.backup_root,
        )
        # On Wednesday Dec 9 (before Sunday Dec 13 23:00): NOT due yet
        wed = timezone.make_aware(datetime(2026, 12, 9, 17, 0), tz)
        status_wed = get_schedule_status(now=wed, backup_root=self.backup_root)
        self.assertFalse(status_wed['is_due'])
        self.assertIsNone(run_scheduled_weekly_backup_if_due(self.backup_root, now=wed))

        # On Monday Dec 14 09:00 (after Sunday Dec 13 23:00): DUE and catches up automatically
        mon_after = timezone.make_aware(datetime(2026, 12, 14, 9, 0), tz)
        status_mon = get_schedule_status(now=mon_after, backup_root=self.backup_root)
        self.assertTrue(status_mon['is_due'])
        ran = run_scheduled_weekly_backup_if_due(self.backup_root, now=mon_after)
        self.assertIsNotNone(ran)
        self.assertEqual(ran['backup_type'], 'WEEKLY')

        # Calling again in the same week skips duplicate run
        self.assertIsNone(run_scheduled_weekly_backup_if_due(self.backup_root, now=mon_after + timedelta(hours=2)))

        # Disabled schedule never triggers
        save_backup_config({'enabled': False, 'last_auto_backup_at': None}, self.backup_root)
        self.assertFalse(get_schedule_status(now=mon_after + timedelta(days=7), backup_root=self.backup_root)['is_due'])

    def test_restore_after_erased_data_and_deleted_db_file(self):
        if connection.vendor == 'postgresql':
            out = io.StringIO()
            call_command('run_weekly_backup', '--type', 'WEEKLY', stdout=out)
            self.assertIn('Backup verified:', out.getvalue())

            snapshots = list_backups(self.backup_root)
            self.assertEqual(len(snapshots), 1)
            backup_id = snapshots[0]['id']

            StockLedger.objects.all().delete()
            InventoryItem.objects.all().delete()
            self.assertEqual(InventoryItem.objects.count(), 0)
            (self.media_root / 'docs' / 'handover_note.txt').unlink()

            restore_out = io.StringIO()
            call_command('restore_backup', 'latest', '--yes', stdout=restore_out)
            self.assertIn(backup_id, restore_out.getvalue())

            self.assertEqual(InventoryItem.objects.count(), 1)
            self.assertEqual(InventoryItem.objects.first().item_name, 'Core Router MX480')
            self.assertEqual(
                (self.media_root / 'docs' / 'handover_note.txt').read_text(encoding='utf-8'),
                'NOC Handover Evidence',
            )

            zip_path = build_backup_zip_file(backup_id, self.backup_root)
            try:
                StockLedger.objects.all().delete()
                InventoryItem.objects.all().delete()
                self.assertEqual(InventoryItem.objects.count(), 0)
                result = restore_backup(zip_path, backup_root=self.backup_root, restored_by='test')
                self.assertIsNotNone(result['safety_snapshot_id'])
                self.assertEqual(InventoryItem.objects.count(), 1)
            finally:
                zip_path.unlink(missing_ok=True)
            return

        # Create a real on-disk SQLite database matching current schema + data
        live_db = self.tmp_path / 'live_test.sqlite3'
        original_db_name = str(connections['default'].settings_dict['NAME'])
        use_uri = original_db_name.startswith('file:')
        with closing(sqlite3.connect(original_db_name, uri=use_uri)) as mem_anchor:
            with closing(sqlite3.connect(str(live_db))) as file_dst:
                mem_anchor.backup(file_dst)

            connections.close_all()
            connections['default'].settings_dict['NAME'] = str(live_db)
            try:
                with patch.dict(settings.DATABASES['default'], {'NAME': str(live_db)}):
                    # 1. Run weekly backup via management command
                    out = io.StringIO()
                    call_command('run_weekly_backup', '--type', 'WEEKLY', stdout=out)
                    self.assertIn('Backup verified:', out.getvalue())

                    snapshots = list_backups(self.backup_root)
                    self.assertEqual(len(snapshots), 1)
                    backup_id = snapshots[0]['id']

                    # 2. Simulate catastrophic data erasure: delete ledger + InventoryItems, media file, and db.sqlite3!
                    StockLedger.objects.all().delete()
                    InventoryItem.objects.all().delete()
                    self.assertEqual(InventoryItem.objects.count(), 0)
                    (self.media_root / 'docs' / 'handover_note.txt').unlink()
                    connections.close_all()
                    live_db.unlink()
                    self.assertFalse(live_db.exists())

                    # 3. Restore via CLI management command (`restore_backup latest --yes`)
                    restore_out = io.StringIO()
                    call_command('restore_backup', 'latest', '--yes', stdout=restore_out)
                    self.assertIn(backup_id, restore_out.getvalue())

                    # 4. Verify erased DB file, inventory items, and media file are all restored!
                    self.assertTrue(live_db.exists())
                    self.assertEqual(InventoryItem.objects.count(), 1)
                    self.assertEqual(InventoryItem.objects.first().item_name, 'Core Router MX480')
                    self.assertEqual(
                        (self.media_root / 'docs' / 'handover_note.txt').read_text(encoding='utf-8'),
                        'NOC Handover Evidence',
                    )

                    # 5. Also verify restoring via ZIP when rows are erased (with safety snapshot created)
                    zip_path = build_backup_zip_file(backup_id, self.backup_root)
                    try:
                        StockLedger.objects.all().delete()
                        InventoryItem.objects.all().delete()
                        self.assertEqual(InventoryItem.objects.count(), 0)
                        result = restore_backup(zip_path, backup_root=self.backup_root, restored_by='test')
                        self.assertIsNotNone(result['safety_snapshot_id'])
                        self.assertEqual(InventoryItem.objects.count(), 1)
                    finally:
                        zip_path.unlink(missing_ok=True)
            finally:
                connections.close_all()
                connections['default'].settings_dict['NAME'] = original_db_name
                connections['default'].ensure_connection()

    def test_web_ui_create_schedule_restore_and_upload_validation(self):
        admin_client = Client()
        admin_client.force_login(self.admin)

        # Update schedule without touching real Windows Task Scheduler
        sched_resp = admin_client.post(
            reverse('accounts:backup_schedule_update'),
            {
                'enabled': 'on',
                'day_of_week': 'Friday',
                'time': '22:30',
                'keep_count': '8',
            },
        )
        self.assertEqual(sched_resp.status_code, 302)
        cfg = get_backup_config(self.backup_root)
        self.assertTrue(cfg['enabled'])
        self.assertEqual(cfg['day_of_week'], 'Friday')
        self.assertEqual(cfg['time'], '22:30')
        self.assertEqual(cfg['keep_count'], 8)

        # Create backup from Web UI
        create_resp = admin_client.post(
            reverse('accounts:backup_create'),
            {'backup_type': 'WEEKLY', 'notes': 'UI backup test'},
        )
        self.assertEqual(create_resp.status_code, 302)
        snapshots = list_backups(self.backup_root)
        self.assertEqual(len(snapshots), 1)
        snap_id = snapshots[0]['id']

        # Erase data, then restore via Web UI button
        StockLedger.objects.all().delete()
        InventoryItem.objects.all().delete()
        self.assertEqual(InventoryItem.objects.count(), 0)

        restore_resp = admin_client.post(reverse('accounts:backup_restore', args=[snap_id]))
        self.assertEqual(restore_resp.status_code, 302)
        self.assertEqual(InventoryItem.objects.count(), 1)

        if connection.vendor == 'postgresql':
            bad_dump = SimpleUploadedFile('corrupt.dump', b'NOT_A_VALID_PG_DUMP', content_type='application/octet-stream')
            bad_resp = admin_client.post(
                reverse('accounts:backup_upload_restore'),
                {'backup_file': bad_dump},
                follow=True,
            )
            self.assertContains(bad_resp, 'PostgreSQL dump TOC verification failed')
        else:
            # Reject invalid uploaded file (non-SQLite / wrong tables)
            bad_sqlite = self.tmp_path / 'not_ims.sqlite3'
            with closing(sqlite3.connect(str(bad_sqlite))) as conn:
                conn.execute('CREATE TABLE foo (id INTEGER PRIMARY KEY);')
                conn.commit()
            self.assertFalse(inspect_sqlite_file(bad_sqlite, require_app_tables=True)['integrity_ok'])

            uploaded_bad = SimpleUploadedFile(
                'not_ims.sqlite3',
                bad_sqlite.read_bytes(),
                content_type='application/octet-stream',
            )
            bad_resp = admin_client.post(
                reverse('accounts:backup_upload_restore'),
                {'backup_file': uploaded_bad},
                follow=True,
            )
            self.assertContains(bad_resp, 'Not a valid MPLS NOC IMS database')

        # Reject Zip Slip archive
        evil_zip = io.BytesIO()
        with zipfile.ZipFile(evil_zip, 'w') as zf:
            zf.writestr('../../evil.txt', 'bad')
        uploaded_evil = SimpleUploadedFile('evil.zip', evil_zip.getvalue(), content_type='application/zip')
        evil_resp = admin_client.post(
            reverse('accounts:backup_upload_restore'),
            {'backup_file': uploaded_evil},
            follow=True,
        )
        self.assertContains(evil_resp, 'Unsafe archive path detected')

        # Accept valid ZIP upload restore
        zip_path = build_backup_zip_file(snap_id, self.backup_root)
        try:
            StockLedger.objects.all().delete()
            InventoryItem.objects.all().delete()
            uploaded_good = SimpleUploadedFile('restore.zip', zip_path.read_bytes(), content_type='application/zip')
            good_resp = admin_client.post(
                reverse('accounts:backup_upload_restore'),
                {'backup_file': uploaded_good},
                follow=True,
            )
            self.assertContains(good_resp, 'Restored database and media from uploaded file')
            self.assertEqual(InventoryItem.objects.count(), 1)
        finally:
            zip_path.unlink(missing_ok=True)

    def test_media_import_staging_excluded_zip_manifest_and_delete_cleanup(self):
        import shutil
        from accounts.backup_service import delete_backup, list_backups

        (self.media_root / 'inventory_po_docs').mkdir(parents=True, exist_ok=True)
        (self.media_root / 'inventory_po_docs' / 'valid_po.pdf').write_bytes(b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n')
        (self.media_root / 'import_staging').mkdir(parents=True, exist_ok=True)
        (self.media_root / 'import_staging' / 'transient_upload.xlsx').write_bytes(b'PK\x03\x04temp')

        info = create_backup(
            backup_type='WEEKLY',
            notes='Staging exclusion & zip inspection check',
            backup_root=self.backup_root,
            keep_count=12,
        )

        snap_dir = Path(info['path'])
        snap_id = info.get('snapshot_id') or snap_dir.name
        # setUp creates docs/handover_note.txt + valid_po.pdf = 2 valid files; import_staging excluded
        self.assertEqual(info['media_files'], 2)
        self.assertFalse((snap_dir / 'media' / 'import_staging').exists())

        zip_path = build_backup_zip_file(snap_id, self.backup_root)
        try:
            with zipfile.ZipFile(zip_path, 'r') as zf:
                names = zf.namelist()
            self.assertFalse(any('import_staging' in n for n in names))
            if (snap_dir / 'media').is_dir():
                self.assertTrue(any(n.endswith('valid_po.pdf') for n in names))
                self.assertFalse(any(n == f'media_{snap_id}.zip' for n in names))

            archived_zip = self.backup_root / f'{snap_id}.zip'
            shutil.copy2(zip_path, archived_zip)
            try:
                listed = {row['id']: row for row in list_backups(self.backup_root)}
                zip_row = listed[f'{snap_id}.zip']
                self.assertTrue(zip_row['integrity_ok'])
                self.assertEqual(zip_row['media_files'], 2)
                self.assertEqual(zip_row['backup_type'], 'WEEKLY')
            finally:
                archived_zip.unlink(missing_ok=True)
        finally:
            zip_path.unlink(missing_ok=True)

        media_backups_dir = self.backup_root / 'media_backups'
        self.assertTrue(list(media_backups_dir.glob(f'media_{snap_id}*')))
        delete_backup(snap_id, self.backup_root)
        self.assertFalse(snap_dir.exists())
        self.assertFalse(list(media_backups_dir.glob(f'media_{snap_id}*')))
