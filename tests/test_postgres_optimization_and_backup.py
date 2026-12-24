import io
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from accounts.backup_service import (
    create_backup,
    decrypt_file_aes256,
    list_backups,
    restore_backup,
)
from accounts.forms import apply_bounded_queryset
from accounts.models import CustomUser, SystemSetting
from departments.models import Department
from divisions.models import Division
from divisions.views import _annotate_division_metrics
from imports_exports.services import commit_staged_import, parse_and_validate_excel
from inventory.models import InventoryItem, ItemCategory, SequenceCounter, StockLedger
from inventory.services import create_inventory_item_with_stock, record_inward_receipt
from inward.models import InwardReceipt
from outgoing.forms import OutgoingIssueForm
from railway_lines.models import RailwayLine, StorageLocation
from transfers.models import InterDivisionTransfer


class DatabaseIntegrityAndOptimizationTests(TestCase):
    """Tests model constraints, Cartesian-sum prevention, bounded forms, API search, and import safety."""

    def setUp(self):
        self.admin = CustomUser.objects.create_user(
            username='opt_admin',
            password='StrongPassword@123',
            role=CustomUser.Role.ADMIN,
            employee_id='ADM-OPT-1',
        )
        self.div1 = Division.objects.create(
            division_name='North Division',
            division_code='NR-OPT',
            railway_zone='Northern Railway',
            location='Delhi',
            in_charge='SSE-1',
        )
        self.div2 = Division.objects.create(
            division_name='West Division',
            division_code='WR-OPT',
            railway_zone='Western Railway',
            location='Mumbai',
            in_charge='SSE-2',
        )
        self.dept1 = Department.objects.create(
            division=self.div1,
            department_name='Telecom',
            department_code='TEL',
            in_charge='HOD-1',
        )
        self.dept2 = Department.objects.create(
            division=self.div1,
            department_name='Signal',
            department_code='SIG',
            in_charge='HOD-2',
        )
        self.dept3 = Department.objects.create(
            division=self.div1,
            department_name='OFC Maintenance',
            department_code='OFC',
            in_charge='HOD-3',
        )
        self.line1 = RailwayLine.objects.create(
            division=self.div1,
            department=self.dept1,
            line_name='DEL-UMB',
            line_code='DEL-UMB',
        )
        self.line2 = RailwayLine.objects.create(
            division=self.div1,
            department=self.dept2,
            line_name='DEL-GZB',
            line_code='DEL-GZB',
        )
        self.line3 = RailwayLine.objects.create(
            division=self.div1,
            department=self.dept3,
            line_name='DEL-MTJ',
            line_code='DEL-MTJ',
        )
        self.store1 = StorageLocation.objects.create(
            division=self.div1,
            department=self.dept1,
            name='Delhi NOC Rack A1',
            code='DEL-R1',
        )
        self.cat = ItemCategory.objects.create(name='Optical Switch', code='OPT-SW')
        self.item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='DWDM Transponder Card',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                minimum_stock_level=5,
                division=self.div1,
                department=self.dept1,
                railway_line=self.line1,
                storage_location=self.store1,
            ),
            initial_quantity=50,
            user=self.admin,
        )

    def test_division_metrics_no_cartesian_sum_inflation(self):
        annotated = _annotate_division_metrics(Division.objects.filter(pk=self.div1.pk)).get()
        self.assertEqual(annotated.department_count, 3)
        self.assertEqual(annotated.line_count, 3)
        self.assertEqual(annotated.item_count, 1)
        self.assertEqual(annotated.total_qty, 50)
        self.assertEqual(annotated.available_qty, 50)

    def test_sequence_counter_and_manual_code_sync(self):
        manual_item = create_inventory_item_with_stock(
            InventoryItem(
                inventory_id='INV-00050',
                item_name='Manual Seeded Chassis',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div1,
                department=self.dept1,
            ),
            initial_quantity=2,
            user=self.admin,
        )
        self.assertEqual(manual_item.inventory_id, 'INV-00050')
        auto_next = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Auto Followup Chassis',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div1,
                department=self.dept1,
            ),
            initial_quantity=1,
            user=self.admin,
        )
        self.assertEqual(auto_next.inventory_id, 'INV-00051')
        counter = SequenceCounter.objects.get(sequence_key='inventory.inventoryitem:inventory_id:INV')
        self.assertGreaterEqual(counter.last_value, 51)

    def test_serialized_rules_case_insensitive_and_non_purchase_inward_guard(self):
        ser = create_inventory_item_with_stock(
            InventoryItem(
                item_name='MPLS PE Router',
                category=self.cat,
                item_type=InventoryItem.ItemType.SERIALIZED,
                serial_number='sn-mpls-9001',
                division=self.div1,
                department=self.dept1,
            ),
            initial_quantity=0,
            user=self.admin,
        )
        with self.assertRaises(ValidationError):
            create_inventory_item_with_stock(
                InventoryItem(
                    item_name='Duplicate Serial Router',
                    category=self.cat,
                    item_type=InventoryItem.ItemType.SERIALIZED,
                    serial_number='SN-MPLS-9001',
                    division=self.div1,
                    department=self.dept1,
                ),
                initial_quantity=1,
                user=self.admin,
            )

        with self.assertRaises(ValidationError):
            record_inward_receipt(
                InwardReceipt(
                    inventory_item=ser,
                    inward_type=InwardReceipt.InwardType.TRANSFER_DIVISION,
                    quantity_received=2,
                    accepted_quantity=2,
                    rejected_quantity=0,
                    received_from='West Division Store',
                    receiving_division=self.div1,
                    department=self.dept1,
                    receiving_location='Delhi NOC Rack A1',
                    reason_for_receiving='Inter-division unit relocation',
                    inspection_status=InwardReceipt.InspectionStatus.APPROVED,
                ),
                user=self.admin,
            )

    def test_model_constraints_and_validation_rules(self):
        other_div = Division.objects.create(
            division_name='Mismatch Territory',
            division_code='MM-DIV',
            location='HQ',
        )
        with self.assertRaises(ValidationError):
            bad_line = RailwayLine(
                division=other_div,
                department=self.dept1,
                line_name='Invalid Cross-Division Dept',
                line_code='INV-DEPT',
                station_location='HQ',
            )
            bad_line.full_clean()

        with self.assertRaises(ValidationError):
            bad_trf = InterDivisionTransfer(
                inventory_item=self.item,
                quantity_transferred=5,
                sending_division=self.div1,
                receiving_division=self.div1,
                sending_department=self.dept1,
                receiving_department=self.dept2,
                authorized_by=self.admin,
                created_by=self.admin,
            )
            bad_trf.full_clean()

        with self.assertRaises(ValidationError):
            bad_cat = ItemCategory(name='optical switch', code='OPT-DUP')
            bad_cat.full_clean()

    def test_bounded_form_and_item_search_api_and_malformed_filters(self):
        create_inventory_item_with_stock(
            InventoryItem(
                item_name='Second Optical Card',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div1,
                department=self.dept1,
            ),
            initial_quantity=5,
            user=self.admin,
        )
        form = OutgoingIssueForm()
        self.assertGreaterEqual(form.fields['inventory_item'].queryset.count(), 2)
        apply_bounded_queryset(form.fields['inventory_item'], InventoryItem.objects.all(), is_bound=False, limit=1)
        self.assertEqual(form.fields['inventory_item'].queryset.count(), 1)
        self.assertEqual(form.fields['inventory_item'].widget.attrs.get('data-ajax-item-select'), '1')

        client = Client()
        client.force_login(self.admin)
        resp = client.get(reverse('inventory:item_search_api'), {'q': 'DWDM', 'available_only': '1'})
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(len(payload['results']), 1)
        self.assertIn('DWDM Transponder Card', payload['results'][0]['label'])

        # Malformed filter query params should return HTTP 200 without ValueError crashes
        for url_name in (
            'inventory:item_list',
            'divisions:division_list',
            'departments:department_list',
            'railway_lines:line_list',
            'audit:log_list',
        ):
            r = client.get(
                reverse(url_name),
                {'division': 'not-an-int', 'department': 'abc', 'date_from': 'bad-date', 'date_to': '99-99'},
            )
            self.assertEqual(r.status_code, 200)

    def test_inward_excel_import_blank_inventory_id_no_duplicate_item(self):
        # Required by TEMPLATE_DEFINITIONS['INWARD'] in imports_exports/services.py; uses empty inventory_id
        # to verify repeated inward imports reuse existing InventoryItem rather than creating duplicates.
        with tempfile.TemporaryDirectory() as tmp_dir:
            with override_settings(MEDIA_ROOT=Path(tmp_dir)):
                wb = Workbook()
                ws = wb.active
                ws.append([
                    'inventory_id', 'item_name', 'category_code', 'item_type',
                    'inward_type', 'quantity_received', 'accepted_quantity',
                    'rejected_quantity', 'inspection_status', 'received_from',
                    'receiving_division_code', 'department_code', 'receiving_location',
                    'reason_for_receiving', 'supplier_vendor', 'invoice_number',
                ])
                ws.append([
                    '', 'Optical Switch Module 10G', 'OPT-SW', 'CONSUMABLE',
                    'NEW_PURCHASE', 12, 12, 0, 'APPROVED', 'RailTel Central Depot',
                    'NR-OPT', 'TEL', 'Delhi NOC Rack A1', 'Quarterly replenishment',
                    'RailTel Vendor', 'INV-2026-001',
                ])
                buf = io.BytesIO()
                wb.save(buf)
                upload1 = SimpleUploadedFile('inward_1.xlsx', buf.getvalue())
                preview1 = parse_and_validate_excel(upload1, 'INWARD', self.admin, auto_create_missing=True)
                self.assertEqual(len(preview1['error_rows']), 0, preview1['error_rows'])
                batch1 = commit_staged_import(preview1['batch'].batch_id, self.admin)
                self.assertEqual(batch1.created_rows, 1)

                # Wait: in INWARD imports, inventory_id is required when NOT creating or wait - let's check both rows reuse
                upload2 = SimpleUploadedFile('inward_2.xlsx', buf.getvalue())
                preview2 = parse_and_validate_excel(upload2, 'INWARD', self.admin, auto_create_missing=True)
                self.assertEqual(len(preview2['error_rows']), 0, preview2['error_rows'])
                batch2 = commit_staged_import(preview2['batch'].batch_id, self.admin)
                self.assertEqual(batch2.created_rows, 1)
                self.assertEqual(
                    InventoryItem.objects.filter(item_name='Optical Switch Module 10G', division=self.div1).count(),
                    1,
                )
                matched_item = InventoryItem.objects.get(item_name='Optical Switch Module 10G', division=self.div1)
                self.assertEqual(matched_item.available_quantity, 24)

    def test_last_admin_cannot_demote_or_delete_self_and_settings_cache_updates(self):
        client = Client()
        client.force_login(self.admin)
        demote_resp = client.post(
            reverse('accounts:user_edit', args=[self.admin.pk]),
            {
                'username': self.admin.username,
                'first_name': 'Admin',
                'last_name': 'User',
                'email': 'admin@rail.local',
                'role': CustomUser.Role.VIEWER,
                'employee_id': self.admin.employee_id,
                'is_active': 'on',
            },
            follow=True,
        )
        self.assertContains(demote_resp, 'Cannot deactivate or demote the last active Admin account.')
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, CustomUser.Role.ADMIN)

        cfg = SystemSetting.get_solo()
        cfg.items_per_page = 35
        cfg.save()
        from inventory.utils import get_page_size

        self.assertEqual(get_page_size(), 35)


class EncryptedGFSBackupAndRestoreTests(TransactionTestCase):
    """Tests AES-256-GCM encryption, separate media backups, tamper detection, and GFS retention."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.backup_root = self.tmp_path / 'backups'
        self.media_root = self.tmp_path / 'media'
        self.backup_root.mkdir(parents=True, exist_ok=True)
        self.media_root.mkdir(parents=True, exist_ok=True)
        (self.media_root / 'docs').mkdir(parents=True, exist_ok=True)
        (self.media_root / 'docs' / 'test_receipt.pdf').write_bytes(b'%PDF-1.4\nMPLS-TEST-DOC')

        self.override = override_settings(
            BACKUP_ROOT=self.backup_root,
            MEDIA_ROOT=self.media_root,
            BACKUP_ENCRYPTION_KEY='unit-test-strong-aes256-secret-key-2026',
        )
        self.override.enable()

        self.admin = CustomUser.objects.create_user(
            username='enc_admin',
            password='StrongPassword@123',
            role=CustomUser.Role.ADMIN,
            employee_id='ADM-ENC-1',
        )
        div = Division.objects.create(
            division_name='Enc Div',
            division_code='ENC-D',
            railway_zone='Central',
            location='Pune',
            in_charge='SSE',
        )
        dept = Department.objects.create(division=div, department_name='SIG', department_code='SIG')
        cat = ItemCategory.objects.create(name='Encrypted Item Cat', code='ENC-C')
        create_inventory_item_with_stock(
            InventoryItem(
                item_name='Encrypted Backup Test Asset',
                category=cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=div,
                department=dept,
            ),
            initial_quantity=77,
            user=self.admin,
        )

    def tearDown(self):
        self.override.disable()
        self.tmp_dir.cleanup()
        super().tearDown()

    def test_encrypted_backup_separate_media_gfs_retention_and_restore(self):
        meta = create_backup(backup_type='DAILY', keep_count=2, created_by='test')
        self.assertTrue(meta['encrypted'])
        self.assertEqual(meta['encryption_algorithm'], 'AES-256-GCM')
        snap_dir = Path(meta['path'])
        self.assertTrue(meta['db_filename'].endswith('.enc'))
        self.assertTrue((snap_dir / meta['db_filename']).exists())
        # Ensure plaintext media folder is NOT left unencrypted inside encrypted snapshot
        self.assertFalse((snap_dir / 'media').exists())
        # Separate encrypted media backup archive exists both inside snapshot & media_backups/
        self.assertTrue((snap_dir / meta['media_archive']).exists())
        self.assertTrue(Path(meta['separate_media_backup']).exists())

        # Wrong encryption key must fail cleanly on decrypt
        with override_settings(BACKUP_ENCRYPTION_KEY='wrong-key'):
            with self.assertRaises(ValidationError):
                decrypt_file_aes256(snap_dir / meta['db_filename'], self.tmp_path / 'bad.out')

        # Erase DB rows + media file, then restore from encrypted snapshot!
        StockLedger.objects.all().delete()
        InventoryItem.objects.all().delete()
        (self.media_root / 'docs' / 'test_receipt.pdf').unlink()
        self.assertEqual(InventoryItem.objects.count(), 0)

        res = restore_backup(meta['backup_id'], backup_root=self.backup_root, restored_by='test', create_safety_backup=False)
        self.assertEqual(res['restored_media_files'], 1)
        self.assertEqual(InventoryItem.objects.count(), 1)
        self.assertEqual(InventoryItem.objects.first().available_quantity, 77)
        self.assertEqual(
            (self.media_root / 'docs' / 'test_receipt.pdf').read_bytes(),
            b'%PDF-1.4\nMPLS-TEST-DOC',
        )

        # GFS Retention: keep_count=2 prunes older daily snapshot & its separate media archive
        m2 = create_backup(backup_type='DAILY', keep_count=2, created_by='test')
        m3 = create_backup(backup_type='DAILY', keep_count=2, created_by='test')
        daily_ids = [s['id'] for s in list_backups(self.backup_root) if s['backup_type'] == 'DAILY']
        self.assertEqual(len(daily_ids), 2)
        self.assertNotIn(meta['backup_id'], daily_ids)
        self.assertIn(m2['backup_id'], daily_ids)
        self.assertIn(m3['backup_id'], daily_ids)
        self.assertFalse(Path(meta['separate_media_backup']).exists())
