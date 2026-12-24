from datetime import timedelta
from io import BytesIO

import pandas as pd
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from accounts.models import CustomUser
from audit.models import ActivityLog
from departments.models import Department
from divisions.models import City, Division
from imports_exports.models import ExcelImportLog
from imports_exports.services import commit_staged_import, parse_and_validate_excel
from inventory.models import InventoryItem, ItemCategory, StockLedger
from inventory.services import (
    approve_inter_division_transfer,
    create_inter_division_transfer,
    create_inventory_item_with_stock,
    dispatch_inter_division_transfer,
    inspect_inward_receipt,
    issue_outgoing_inventory,
    receive_inter_division_transfer,
    record_inward_receipt,
    record_return_and_faulty,
    reject_or_cancel_transfer,
    transition_return_repair_status,
)
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from railway_lines.models import RailwayLine, StorageLocation
from reports.models import GeneratedReport
from reports.services import build_report_dataset
from returns.models import ReturnedFaultyItem
from transfers.models import InterDivisionTransfer


class RailwayInventorySystemTests(TestCase):
    def setUp(self):
        self.admin = CustomUser.objects.create_user(
            username='testadmin',
            password='Password123!',
            role=CustomUser.Role.ADMIN,
            employee_id='ADM-01',
        )
        self.viewer = CustomUser.objects.create_user(
            username='testviewer',
            password='Password123!',
            role=CustomUser.Role.VIEWER,
            employee_id='VW-01',
        )
        self.div_a = Division.objects.create(
            division_name='Northern Division',
            division_code='NR-DEL',
            railway_zone='Northern Railway',
            location='New Delhi',
            in_charge='Chief Controller A',
        )
        self.div_b = Division.objects.create(
            division_name='Western Division',
            division_code='WR-BCT',
            railway_zone='Western Railway',
            location='Mumbai Central',
            in_charge='Chief Controller B',
        )
        self.dept_a = Department.objects.create(
            division=self.div_a,
            department_name='Signal & Telecom',
            department_code='ST',
            in_charge='S&T Head A',
        )
        self.dept_b = Department.objects.create(
            division=self.div_b,
            department_name='Signal & Telecom',
            department_code='ST',
            in_charge='S&T Head B',
        )
        self.line_a = RailwayLine.objects.create(
            division=self.div_a,
            department=self.dept_a,
            line_name='Delhi - Ambala Line',
            line_code='DEL-UMB',
            station_location='Panipat',
        )
        self.store_a = StorageLocation.objects.create(
            division=self.div_a,
            department=self.dept_a,
            name='Delhi Central Store',
            code='DEL-S1',
        )
        self.cat_sig = ItemCategory.objects.create(name='Signaling', code='SIG')

        self.consumable = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Axle Counter Board',
                category=self.cat_sig,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                part_number='ACB-100',
                minimum_stock_level=5,
                division=self.div_a,
                department=self.dept_a,
                railway_line=self.line_a,
                storage_location=self.store_a,
            ),
            initial_quantity=20,
            user=self.admin,
        )
        self.serialized = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Point Machine',
                category=self.cat_sig,
                item_type=InventoryItem.ItemType.SERIALIZED,
                part_number='PM-220',
                serial_number='SN-PM-001',
                minimum_stock_level=0,
                division=self.div_a,
                department=self.dept_a,
                railway_line=self.line_a,
                storage_location=self.store_a,
            ),
            initial_quantity=1,
            user=self.admin,
        )

    def test_role_permissions_backend_enforced(self):
        viewer_client = Client()
        viewer_client.force_login(self.viewer)

        # Viewer CAN read authorized pages
        for url in [
            reverse('dashboard:index'),
            reverse('dashboard:global_search') + '?q=Axle',
            reverse('inventory:item_list'),
            reverse('inventory:item_detail', args=[self.consumable.pk]),
            reverse('outgoing:issue_list'),
            reverse('inward:receipt_list'),
            reverse('returns:return_list'),
            reverse('transfers:transfer_list'),
            reverse('divisions:division_list'),
            reverse('divisions:division_detail', args=[self.div_a.pk]),
            reverse('departments:department_list'),
            reverse('railway_lines:line_list'),
            reverse('railway_lines:line_compare'),
            reverse('reports:report_hub'),
        ]:
            resp = viewer_client.get(url)
            self.assertEqual(resp.status_code, 200, f'Viewer should be able to view {url}')

        # Viewer MUST receive 403 Forbidden on every Admin-only endpoint
        forbidden_gets = [
            reverse('inventory:item_create'),
            reverse('inventory:item_edit', args=[self.consumable.pk]),
            reverse('inventory:category_create'),
            reverse('divisions:division_create'),
            reverse('departments:department_create'),
            reverse('railway_lines:line_create'),
            reverse('railway_lines:storage_create'),
            reverse('outgoing:issue_create'),
            reverse('inward:receipt_create'),
            reverse('returns:return_create'),
            reverse('transfers:transfer_create'),
            reverse('imports_exports:import_hub'),
            reverse('imports_exports:download_template', args=['INVENTORY_MASTER']),
            reverse('imports_exports:export_excel', args=['inventory_master']),
            reverse('reports:report_generate'),
            reverse('accounts:user_list'),
            reverse('accounts:user_create'),
            reverse('accounts:settings'),
            reverse('audit:log_list'),
        ]
        for url in forbidden_gets:
            resp = viewer_client.get(url)
            self.assertEqual(resp.status_code, 403, f'Viewer must get 403 on GET {url}')

        forbidden_posts = [
            reverse('inventory:item_adjust', args=[self.consumable.pk]),
            reverse('outgoing:issue_create'),
            reverse('inward:receipt_create'),
            reverse('returns:return_create'),
            reverse('transfers:transfer_create'),
            reverse('reports:report_generate'),
            reverse('accounts:user_create'),
            reverse('accounts:settings'),
        ]
        for url in forbidden_posts:
            resp = viewer_client.post(url, data={})
            self.assertEqual(resp.status_code, 403, f'Viewer must get 403 on POST {url}')

        # Public registration is disabled
        self.assertEqual(viewer_client.get('/accounts/register/').status_code, 404)

    def test_report_sharing_with_viewer(self):
        private_rpt = GeneratedReport.objects.create(
            report_type=GeneratedReport.ReportType.COMPLETE_INVENTORY,
            title='Admin Only Stock Snapshot',
            is_shared_with_viewers=False,
            generated_by=self.admin,
        )
        shared_rpt = GeneratedReport.objects.create(
            report_type=GeneratedReport.ReportType.DIVISION_WISE,
            title='Shared Division Snapshot',
            is_shared_with_viewers=True,
            generated_by=self.admin,
        )
        viewer_client = Client()
        viewer_client.force_login(self.viewer)
        self.assertEqual(viewer_client.get(reverse('reports:report_detail', args=[private_rpt.pk])).status_code, 403)
        self.assertEqual(viewer_client.get(reverse('reports:report_detail', args=[shared_rpt.pk])).status_code, 200)

    def test_outgoing_issue_and_negative_stock_prevention(self):
        # Cannot issue more than available
        over_issue = OutgoingIssue(
            inventory_item=self.consumable,
            quantity_issued=25,
            recipient_name='Ravi',
            employee_id='EMP-99',
            division=self.div_a,
            department=self.dept_a,
            purpose_of_issue='Test over-issue',
        )
        with self.assertRaises(ValidationError):
            issue_outgoing_inventory(over_issue, user=self.admin)

        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.available_quantity, 20)

        # Valid issue
        issue = issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=self.consumable,
                quantity_issued=8,
                recipient_name='Suresh Kumar',
                employee_id='EMP-100',
                division=self.div_a,
                department=self.dept_a,
                railway_line=self.line_a,
                purpose_of_issue='Track circuit maintenance',
            ),
            user=self.admin,
        )
        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.available_quantity, 12)
        self.assertEqual(self.consumable.issued_quantity, 8)
        self.assertEqual(self.consumable.total_quantity, 20)
        self.assertTrue(StockLedger.objects.filter(reference_id=issue.transaction_id).exists())

        # Serialized item cannot be issued twice
        issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=self.serialized,
                quantity_issued=1,
                recipient_name='A. Khan',
                employee_id='EMP-101',
                division=self.div_a,
                department=self.dept_a,
                purpose_of_issue='Install at signal post',
            ),
            user=self.admin,
        )
        with self.assertRaises(ValidationError):
            issue_outgoing_inventory(
                OutgoingIssue(
                    inventory_item=self.serialized,
                    quantity_issued=1,
                    recipient_name='B. Das',
                    employee_id='EMP-102',
                    division=self.div_a,
                    department=self.dept_a,
                    purpose_of_issue='Duplicate issue attempt',
                ),
                user=self.admin,
            )

    def test_duplicate_serial_number_prevented(self):
        dup = InventoryItem(
            item_name='Duplicate Machine',
            category=self.cat_sig,
            item_type=InventoryItem.ItemType.SERIALIZED,
            serial_number='SN-PM-001',
            division=self.div_a,
            department=self.dept_a,
        )
        with self.assertRaises(ValidationError):
            create_inventory_item_with_stock(dup, initial_quantity=1, user=self.admin)

    def test_inward_inspection_gate(self):
        # Pending inspection does NOT add stock
        rec = record_inward_receipt(
            InwardReceipt(
                inventory_item=self.consumable,
                item_category=self.cat_sig,
                inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
                quantity_received=10,
                received_from='Vendor X',
                receiving_division=self.div_a,
                department=self.dept_a,
                receiving_location='Delhi Central Store',
                reason_for_receiving='Quarterly restock',
                inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            ),
            user=self.admin,
        )
        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.available_quantity, 20)
        self.assertFalse(rec.stock_posted)

        # Partial acceptance adds ONLY accepted quantity
        inspect_inward_receipt(
            rec.pk,
            inspection_status=InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
            accepted_quantity=7,
            remarks='3 damaged in transit',
            user=self.admin,
        )
        self.consumable.refresh_from_db()
        rec.refresh_from_db()
        self.assertEqual(self.consumable.available_quantity, 27)
        self.assertEqual(rec.accepted_quantity, 7)
        self.assertEqual(rec.rejected_quantity, 3)
        self.assertTrue(rec.stock_posted)

        # Cannot re-inspect/double-post
        with self.assertRaises(ValidationError):
            inspect_inward_receipt(
                rec.pk,
                inspection_status=InwardReceipt.InspectionStatus.APPROVED,
                user=self.admin,
            )

    def test_return_faulty_repair_approval_and_scrap_workflow(self):
        issue = issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=self.consumable,
                quantity_issued=6,
                recipient_name='Manoj',
                employee_id='EMP-200',
                division=self.div_a,
                department=self.dept_a,
                purpose_of_issue='Field trial',
            ),
            user=self.admin,
        )
        # Return 4 units -> placed in returned_inspection_quantity
        ret1 = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=self.consumable,
                outgoing_issue=issue,
                returned_quantity=2,
                returned_by_name='Manoj',
                employee_id='EMP-200',
                division=self.div_a,
                department=self.dept_a,
                reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
                fault_description='Power board burnt',
                physical_condition=InventoryItem.Condition.FAULTY,
            ),
            user=self.admin,
        )
        ret2 = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=self.consumable,
                outgoing_issue=issue,
                returned_quantity=2,
                returned_by_name='Manoj',
                employee_id='EMP-200',
                division=self.div_a,
                department=self.dept_a,
                reason_for_return=ReturnedFaultyItem.ReturnReason.PHYSICALLY_DAMAGED,
                fault_description='Crushed casing',
                physical_condition=InventoryItem.Condition.DAMAGED,
            ),
            user=self.admin,
        )
        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.available_quantity, 14)
        self.assertEqual(self.consumable.issued_quantity, 2)
        self.assertEqual(self.consumable.returned_inspection_quantity, 4)

        # Move ret1: Pending -> Confirmed Faulty -> Under Repair -> (cannot jump directly to Ready for Reuse!)
        transition_return_repair_status(
            ret1.pk,
            new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
            inspection_remarks='Fault verified',
            user=self.admin,
        )
        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.faulty_quantity, 2)
        self.assertEqual(self.consumable.returned_inspection_quantity, 2)

        transition_return_repair_status(
            ret1.pk,
            new_status=ReturnedFaultyItem.RepairStatus.UNDER_REPAIR,
            inspection_remarks='In repair bench',
            user=self.admin,
        )
        with self.assertRaises(ValidationError):
            transition_return_repair_status(
                ret1.pk,
                new_status=ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
                inspection_remarks='Skipping repair completion',
                user=self.admin,
            )

        transition_return_repair_status(
            ret1.pk,
            new_status=ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
            inspection_remarks='Bench repair finished',
            user=self.admin,
        )
        transition_return_repair_status(
            ret1.pk,
            new_status=ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
            inspection_remarks='Passed post-repair QC inspection',
            user=self.admin,
        )
        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.available_quantity, 16)
        self.assertEqual(self.consumable.under_repair_quantity, 0)

        # Scrap ret2 -> excluded from total_quantity and available_quantity
        transition_return_repair_status(
            ret2.pk,
            new_status=ReturnedFaultyItem.RepairStatus.BEYOND_REPAIR,
            inspection_remarks='Beyond economical repair',
            user=self.admin,
        )
        transition_return_repair_status(
            ret2.pk,
            new_status=ReturnedFaultyItem.RepairStatus.SCRAPPED,
            inspection_remarks='Condemned & scrapped',
            user=self.admin,
        )
        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.scrapped_quantity, 2)
        self.assertEqual(self.consumable.faulty_quantity, 0)
        self.assertEqual(self.consumable.total_quantity, 18)  # 20 initial - 2 scrapped

    def test_inter_division_transfer_no_double_counting(self):
        # 1. Consumable transfer Div A -> Div B (qty 5)
        trf = create_inter_division_transfer(
            InterDivisionTransfer(
                inventory_item=self.consumable,
                quantity_transferred=5,
                sending_division=self.div_a,
                sending_department=self.dept_a,
                sending_location='Delhi Store',
                receiving_division=self.div_b,
                receiving_department=self.dept_b,
                receiving_location='Mumbai Store',
                transfer_reason='Balancing stock',
            ),
            user=self.admin,
        )
        approve_inter_division_transfer(trf.pk, user=self.admin)
        dispatch_inter_division_transfer(trf.pk, dispatch_remarks='Dispatched', user=self.admin)

        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.available_quantity, 15)
        self.assertEqual(self.consumable.in_transit_quantity, 5)
        self.assertEqual(self.consumable.total_quantity, 20)
        # Destination division must NOT have stock before confirmation
        self.assertFalse(InventoryItem.objects.filter(division=self.div_b, item_name='Axle Counter Board').exists())

        # Confirm receipt -> moves from in_transit to receiving division
        receive_inter_division_transfer(trf.pk, receiving_remarks='Received OK', user=self.admin)
        self.consumable.refresh_from_db()
        dest_item = InventoryItem.objects.get(division=self.div_b, item_name='Axle Counter Board')
        self.assertEqual(self.consumable.in_transit_quantity, 0)
        self.assertEqual(self.consumable.available_quantity, 15)
        self.assertEqual(self.consumable.total_quantity, 15)
        self.assertEqual(dest_item.available_quantity, 5)
        self.assertEqual(dest_item.total_quantity, 5)

        # 2. Serialized transfer & rejection rollback
        trf_ser = create_inter_division_transfer(
            InterDivisionTransfer(
                inventory_item=self.serialized,
                quantity_transferred=1,
                sending_division=self.div_a,
                sending_department=self.dept_a,
                sending_location='Delhi Store',
                receiving_division=self.div_b,
                receiving_department=self.dept_b,
                receiving_location='Mumbai Store',
                transfer_reason='Relocate spare machine',
            ),
            user=self.admin,
        )
        approve_inter_division_transfer(trf_ser.pk, user=self.admin)
        dispatch_inter_division_transfer(trf_ser.pk, user=self.admin)
        self.serialized.refresh_from_db()
        self.assertEqual(self.serialized.available_quantity, 0)
        self.assertEqual(self.serialized.in_transit_quantity, 1)

        receive_inter_division_transfer(trf_ser.pk, user=self.admin)
        self.serialized.refresh_from_db()
        self.assertEqual(self.serialized.division_id, self.div_b.id)
        self.assertEqual(self.serialized.available_quantity, 1)
        self.assertEqual(self.serialized.in_transit_quantity, 0)

        # 3. Cancel in-transit transfer restores stock to sender
        trf_cancel = create_inter_division_transfer(
            InterDivisionTransfer(
                inventory_item=self.consumable,
                quantity_transferred=3,
                sending_division=self.div_a,
                sending_department=self.dept_a,
                sending_location='Delhi Store',
                receiving_division=self.div_b,
                receiving_department=self.dept_b,
                receiving_location='Mumbai Store',
                transfer_reason='Cancel test',
            ),
            user=self.admin,
        )
        approve_inter_division_transfer(trf_cancel.pk, user=self.admin)
        dispatch_inter_division_transfer(trf_cancel.pk, user=self.admin)
        reject_or_cancel_transfer(trf_cancel.pk, new_status=InterDivisionTransfer.Status.CANCELLED, remarks='Cancelled en route', user=self.admin)
        self.consumable.refresh_from_db()
        self.assertEqual(self.consumable.available_quantity, 15)
        self.assertEqual(self.consumable.in_transit_quantity, 0)

    def test_excel_import_validation_and_export_and_all_reports(self):
        # Create an Excel workbook with 1 valid row and 2 invalid rows (duplicate serial + unknown division)
        df = pd.DataFrame([
            {
                'inventory_id': '',
                'item_name': 'Track Relay QN1',
                'item_description': 'DC neutral line relay',
                'category_code': 'SIG',
                'item_type': 'CONSUMABLE',
                'part_number': 'QN1-24V',
                'serial_number': '',
                'manufacturer': 'Siemens',
                'model_number': 'QN1',
                'unit_of_measurement': 'Nos',
                'quantity': 12,
                'minimum_stock_level': 4,
                'division_code': 'NR-DEL',
                'department_code': 'ST',
                'line_code': 'DEL-UMB',
                'station_location': 'Delhi',
                'storage_code': 'DEL-S1',
                'purchase_date': '2026-11-01',
                'warranty_expiry_date': '2028-11-01',
                'inventory_condition': 'NEW',
                'remarks': 'Valid import row',
            },
            {
                'inventory_id': '',
                'item_name': 'Duplicate Point Machine',
                'item_description': '',
                'category_code': 'SIG',
                'item_type': 'SERIALIZED',
                'part_number': 'PM-220',
                'serial_number': 'SN-PM-001',  # Duplicate!
                'manufacturer': '',
                'model_number': '',
                'unit_of_measurement': 'Unit',
                'quantity': 1,
                'minimum_stock_level': 0,
                'division_code': 'NR-DEL',
                'department_code': 'ST',
                'line_code': '',
                'station_location': '',
                'storage_code': '',
                'purchase_date': '',
                'warranty_expiry_date': '',
                'inventory_condition': 'NEW',
                'remarks': '',
            },
            {
                'inventory_id': '',
                'item_name': 'Bad Division Row',
                'item_description': '',
                'category_code': 'SIG',
                'item_type': 'CONSUMABLE',
                'part_number': '',
                'serial_number': '',
                'manufacturer': '',
                'model_number': '',
                'unit_of_measurement': 'Nos',
                'quantity': -5,  # Negative!
                'minimum_stock_level': 2,
                'division_code': 'INVALID-DIV',
                'department_code': 'ST',
                'line_code': '',
                'station_location': '',
                'storage_code': '',
                'purchase_date': '',
                'warranty_expiry_date': '',
                'inventory_condition': 'NEW',
                'remarks': '',
            },
        ])
        buf = BytesIO()
        with pd.ExcelWriter(buf, engine='openpyxl') as writer:
            df.to_excel(writer, index=False)
        buf.seek(0)
        uploaded = SimpleUploadedFile('test_import.xlsx', buf.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        preview = parse_and_validate_excel(uploaded, ExcelImportLog.ImportType.INVENTORY_MASTER, self.admin)
        self.assertEqual(len(preview['valid_rows']), 1)
        self.assertEqual(len(preview['error_rows']), 2)
        batch = commit_staged_import(preview['batch'].batch_id, user=self.admin)
        self.assertEqual(batch.imported_rows, 1)
        self.assertEqual(batch.rejected_rows, 2)
        self.assertEqual(batch.status, ExcelImportLog.Status.PARTIAL)
        self.assertTrue(InventoryItem.objects.filter(item_name='Track Relay QN1', available_quantity=12).exists())

        # Verify all 12 Excel exports return valid xlsx workbooks
        admin_client = Client()
        admin_client.force_login(self.admin)
        for slug in [
            'inventory_master', 'available', 'outgoing', 'inward',
            'returned', 'faulty', 'division_wise', 'department_wise',
            'line_wise', 'transfers', 'low_stock', 'employee_wise',
        ]:
            resp = admin_client.get(reverse('imports_exports:export_excel', args=[slug]))
            self.assertEqual(resp.status_code, 200)
            wb = load_workbook(BytesIO(resp.content))
            self.assertIn('Report', wb.sheetnames)

        # Verify all 15 report datasets execute cleanly
        for rpt_type, _ in GeneratedReport.ReportType.choices:
            title, cols, rows = build_report_dataset(rpt_type, {})
            self.assertTrue(len(title) > 0)
            self.assertTrue(len(cols) > 0)

        # Verify dashboard reflects live stock updates
        dash_resp = admin_client.get(reverse('dashboard:index'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, 'Axle Counter Board')
        self.assertTrue(ActivityLog.objects.filter(action=ActivityLog.Action.EXCEL_IMPORT).exists())

    def test_complete_http_end_to_end_workflow(self):
        """Tests full HTTP POST/GET lifecycle across all UI forms, views, and dashboard updates."""
        client = Client()
        client.force_login(self.admin)

        # Verify all Admin GET pages render HTTP 200 without template/URL errors
        for url in [
            reverse('dashboard:index'),
            reverse('dashboard:global_search') + '?q=NR-DEL',
            reverse('inventory:item_list'),
            reverse('inventory:item_create'),
            reverse('inventory:category_list'),
            reverse('inventory:ledger_list'),
            reverse('outgoing:issue_list'),
            reverse('outgoing:issue_create'),
            reverse('outgoing:employee_records'),
            reverse('inward:receipt_list'),
            reverse('inward:receipt_create'),
            reverse('returns:return_list'),
            reverse('returns:return_create'),
            reverse('transfers:transfer_list'),
            reverse('transfers:transfer_create'),
            reverse('divisions:division_list'),
            reverse('divisions:division_create'),
            reverse('departments:department_list'),
            reverse('departments:department_create'),
            reverse('railway_lines:line_list'),
            reverse('railway_lines:line_compare'),
            reverse('railway_lines:storage_list'),
            reverse('reports:report_hub'),
            reverse('imports_exports:import_hub'),
            reverse('accounts:user_list'),
            reverse('accounts:user_create'),
            reverse('accounts:profile'),
            reverse('accounts:settings'),
            reverse('audit:log_list'),
        ]:
            resp = client.get(url)
            self.assertEqual(resp.status_code, 200, f'Expected 200 on GET {url}')

        # 1. Add new stock via HTTP POST
        resp = client.post(reverse('inventory:item_create'), {
            'item_name': 'E2E Signal Relay Unit',
            'category': self.cat_sig.pk,
            'item_type': InventoryItem.ItemType.CONSUMABLE,
            'part_number': 'REL-E2E-1',
            'unit_of_measurement': 'Nos',
            'initial_quantity': 30,
            'minimum_stock_level': 5,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'station_location': 'New Delhi',
            'storage_location': self.store_a.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
        })
        self.assertEqual(resp.status_code, 302)
        new_item = InventoryItem.objects.get(item_name='E2E Signal Relay Unit')
        self.assertEqual(new_item.available_quantity, 30)

        # 2. Issue inventory to an employee via HTTP POST & check stock reduction
        resp = client.post(reverse('outgoing:issue_create'), {
            'inventory_item': new_item.pk,
            'quantity_issued': 10,
            'recipient_name': 'Karan Mehta',
            'employee_id': 'EMP-E2E-1',
            'email': 'karan@railways.gov.in',
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'station_location': 'Panipat',
            'issue_date': str(timezone.localdate()),
            'expected_return_date': str(timezone.localdate() + timedelta(days=14)),
            'purpose_of_issue': 'Signal relay upgrade',
            'status': OutgoingIssue.Status.ISSUED,
        })
        self.assertEqual(resp.status_code, 302)
        new_item.refresh_from_db()
        self.assertEqual(new_item.available_quantity, 20)
        self.assertEqual(new_item.issued_quantity, 10)
        issue = OutgoingIssue.objects.get(inventory_item=new_item)

        # 3. Receive returned inventory via HTTP POST -> Inspection stock
        resp = client.post(reverse('returns:return_create'), {
            'outgoing_issue': issue.pk,
            'inventory_item': new_item.pk,
            'return_source': ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            'returned_quantity': 4,
            'returned_by_name': 'Karan Mehta',
            'employee_id': 'EMP-E2E-1',
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'return_date': str(timezone.localdate()),
            'reason_for_return': ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
            'physical_condition': InventoryItem.Condition.FAULTY,
            'fault_description': 'Relay contact pitted',
        })
        self.assertEqual(resp.status_code, 302)
        new_item.refresh_from_db()
        self.assertEqual(new_item.issued_quantity, 6)
        self.assertEqual(new_item.returned_inspection_quantity, 4)
        ret = ReturnedFaultyItem.objects.get(inventory_item=new_item)

        # 4. Mark faulty -> Under Repair -> Repair Completed -> Approve for Reuse via HTTP POST
        for next_st, rmk in [
            (ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY, 'Confirmed faulty'),
            (ReturnedFaultyItem.RepairStatus.UNDER_REPAIR, 'Sent to bench'),
            (ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED, 'Contacts replaced'),
            (ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE, 'QC approved'),
        ]:
            resp = client.post(reverse('returns:return_transition', args=[ret.pk]), {
                'new_status': next_st,
                'inspection_remarks': rmk,
            })
            self.assertEqual(resp.status_code, 302)

        new_item.refresh_from_db()
        self.assertEqual(new_item.available_quantity, 24)
        self.assertEqual(new_item.under_repair_quantity, 0)
        self.assertEqual(new_item.faulty_quantity, 0)

        # 5. Transfer stock between divisions via HTTP POST
        resp = client.post(reverse('transfers:transfer_create'), {
            'inventory_item': new_item.pk,
            'quantity_transferred': 5,
            'sending_division': self.div_a.pk,
            'sending_department': self.dept_a.pk,
            'sending_location': 'Delhi Store',
            'receiving_division': self.div_b.pk,
            'receiving_department': self.dept_b.pk,
            'receiving_location': 'Mumbai Store',
            'transfer_date': str(timezone.localdate()),
            'transfer_reason': 'Western division requirement',
        })
        self.assertEqual(resp.status_code, 302)
        trf = InterDivisionTransfer.objects.get(inventory_item=new_item)
        client.post(reverse('transfers:transfer_approve', args=[trf.pk]))
        client.post(reverse('transfers:transfer_dispatch', args=[trf.pk]), {'dispatch_remarks': 'Train #12952'})
        new_item.refresh_from_db()
        self.assertEqual(new_item.available_quantity, 19)
        self.assertEqual(new_item.in_transit_quantity, 5)

        client.post(reverse('transfers:transfer_receive', args=[trf.pk]), {'receiving_remarks': 'Received in Mumbai'})
        new_item.refresh_from_db()
        dest = InventoryItem.objects.get(division=self.div_b, item_name='E2E Signal Relay Unit')
        self.assertEqual(new_item.in_transit_quantity, 0)
        self.assertEqual(new_item.available_quantity, 19)
        self.assertEqual(dest.available_quantity, 5)

        # 6. Confirm dashboard context totals update accurately
        dash = client.get(reverse('dashboard:index'))
        self.assertEqual(dash.status_code, 200)
        kpis = dash.context['kpis']
        self.assertEqual(kpis['available_inventory'], 20 + 1 + 19 + 5)  # consumable(20) + serialized(1) + new_item(19) + dest(5)
        self.assertEqual(kpis['issued_inventory'], 6)
        self.assertEqual(kpis['in_transit_inventory'], 0)

        # 7. Confirm Viewer cannot mutate anything
        v_client = Client()
        v_client.force_login(self.viewer)
        self.assertEqual(v_client.post(reverse('transfers:transfer_create'), {}).status_code, 403)
        self.assertEqual(v_client.post(reverse('returns:return_transition', args=[ret.pk]), {}).status_code, 403)

    def test_login_logo_small_and_all_delete_options_and_rbac(self):
        """Verifies small login logo CSS and Admin-only delete across all modules with stock reversal."""
        # 1. Login page & CSS sizing check
        anon = Client()
        login_resp = anon.get(reverse('accounts:login'))
        self.assertEqual(login_resp.status_code, 200)
        self.assertContains(login_resp, 'login-brand-logo')
        self.assertContains(login_resp, 'height="44"')
        self.assertContains(login_resp, 'railway.css?v=20261216_fix1')

        from pathlib import Path
        css_text = Path('static/css/railway.css').read_text(encoding='utf-8')
        self.assertIn('.login-brand-logo', css_text)
        self.assertIn('height: 44px;', css_text)

        # Prepare disposable records for RBAC & delete tests
        city = City.objects.create(name='Jaipur', code='JP')
        extra_div = Division.objects.create(
            division_name='Jaipur Division',
            division_code='NWR-JP',
            railway_zone='North Western Railway',
            city=city,
            location='Jaipur',
            in_charge='Chief JP',
        )
        extra_dept = Department.objects.create(
            division=extra_div,
            department_name='Telecom',
            department_code='TEL',
            in_charge='Head TEL',
        )
        extra_line = RailwayLine.objects.create(
            division=extra_div,
            department=extra_dept,
            line_name='Jaipur - Ajmer',
            line_code='JP-AII',
            station_location='Jaipur Jn',
        )
        extra_store = StorageLocation.objects.create(
            division=extra_div,
            department=extra_dept,
            name='Jaipur Store',
            code='JP-S1',
        )
        extra_cat = ItemCategory.objects.create(name='Test Category', code='TST')
        extra_user = CustomUser.objects.create_user(
            username='tempviewer',
            password='Password123!',
            role=CustomUser.Role.VIEWER,
        )
        rpt = GeneratedReport.objects.create(
            report_type=GeneratedReport.ReportType.COMPLETE_INVENTORY,
            title='Disposable Report',
            generated_by=self.admin,
        )
        imp_log = ExcelImportLog.objects.create(
            import_type=ExcelImportLog.ImportType.INVENTORY_MASTER,
            file_name='dummy.xlsx',
            uploaded_by=self.admin,
            status=ExcelImportLog.Status.CANCELLED,
        )
        act_log = ActivityLog.objects.create(
            user=self.admin,
            username=self.admin.username,
            user_role='Admin',
            module='Test',
            action=ActivityLog.Action.CREATE,
            remarks='Disposable log',
        )

        # Create transactions to test stock-safe deletion
        item_del = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Disposable Router',
                category=extra_cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div_a,
                department=self.dept_a,
            ),
            initial_quantity=10,
            user=self.admin,
        )
        inw = record_inward_receipt(
            InwardReceipt(
                inventory_item=item_del,
                item_category=extra_cat,
                inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
                quantity_received=5,
                received_from='Vendor Z',
                receiving_division=self.div_a,
                department=self.dept_a,
                receiving_location='Delhi Store',
                reason_for_receiving='Test inward',
                inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            ),
            user=self.admin,
        )
        inspect_inward_receipt(inw.pk, inspection_status=InwardReceipt.InspectionStatus.APPROVED, user=self.admin)
        item_del.refresh_from_db()
        self.assertEqual(item_del.available_quantity, 15)

        out = issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=item_del,
                quantity_issued=4,
                recipient_name='Tester',
                employee_id='EMP-900',
                division=self.div_a,
                department=self.dept_a,
                purpose_of_issue='Test delete',
            ),
            user=self.admin,
        )
        ret = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=item_del,
                outgoing_issue=out,
                returned_quantity=2,
                returned_by_name='Tester',
                employee_id='EMP-900',
                division=self.div_a,
                department=self.dept_a,
                reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
            ),
            user=self.admin,
        )
        transition_return_repair_status(
            ret.pk,
            new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
            inspection_remarks='Faulty test',
            user=self.admin,
        )
        trf = create_inter_division_transfer(
            InterDivisionTransfer(
                inventory_item=item_del,
                quantity_transferred=3,
                sending_division=self.div_a,
                sending_department=self.dept_a,
                sending_location='Delhi Store',
                receiving_division=self.div_b,
                receiving_department=self.dept_b,
                receiving_location='Mumbai Store',
                transfer_reason='Test transfer delete',
            ),
            user=self.admin,
        )
        approve_inter_division_transfer(trf.pk, user=self.admin)
        dispatch_inter_division_transfer(trf.pk, user=self.admin)
        receive_inter_division_transfer(trf.pk, user=self.admin)
        trf.refresh_from_db()
        item_del.refresh_from_db()
        # 10 + 5(inw) - 4(out) - 3(trf) = 8 available, 2 issued, 2 faulty
        self.assertEqual(item_del.available_quantity, 8)
        self.assertEqual(item_del.issued_quantity, 2)
        self.assertEqual(item_del.faulty_quantity, 2)

        # 1b. Verify all list & detail pages render 200 and include delete buttons for Admin (and hide them for Viewer)
        admin_client = Client()
        admin_client.force_login(self.admin)
        v_client = Client()
        v_client.force_login(self.viewer)
        admin_only_pages_with_delete = [
            reverse('accounts:user_list'),
            reverse('accounts:user_edit', args=[extra_user.pk]),
            reverse('imports_exports:import_hub'),
            reverse('imports_exports:import_preview', args=[imp_log.batch_id]),
        ]
        shared_pages_with_delete = [
            reverse('divisions:city_list'),
            reverse('divisions:city_detail', args=[city.pk]),
            reverse('divisions:division_list'),
            reverse('divisions:division_detail', args=[extra_div.pk]),
            reverse('departments:department_list'),
            reverse('departments:department_detail', args=[extra_dept.pk]),
            reverse('railway_lines:line_list'),
            reverse('railway_lines:line_detail', args=[extra_line.pk]),
            reverse('railway_lines:storage_list'),
            reverse('inventory:category_list'),
            reverse('inventory:category_detail', args=[extra_cat.pk]),
            reverse('inventory:item_list'),
            reverse('inventory:item_detail', args=[item_del.pk]),
            reverse('outgoing:issue_list'),
            reverse('outgoing:issue_detail', args=[out.pk]),
            reverse('inward:receipt_list'),
            reverse('inward:receipt_detail', args=[inw.pk]),
            reverse('returns:return_list'),
            reverse('returns:return_detail', args=[ret.pk]),
            reverse('transfers:transfer_list'),
            reverse('transfers:transfer_detail', args=[trf.pk]),
            reverse('reports:report_hub'),
            reverse('reports:report_detail', args=[rpt.pk]),
        ]
        for url in admin_only_pages_with_delete + shared_pages_with_delete:
            r = admin_client.get(url)
            self.assertEqual(r.status_code, 200, f'Expected 200 for Admin on {url}')
            self.assertContains(r, 'bi-trash', msg_prefix=f'Expected delete icon on {url}')
            self.assertContains(r, 'Delete', msg_prefix=f'Expected Delete label on {url}')
            self.assertNotContains(r, 'mpls_tab_', msg_prefix=f'Same-tab navigation expected on {url}')
        for immutable_url in (reverse('inventory:ledger_list'), reverse('audit:log_list')):
            imm_r = admin_client.get(immutable_url)
            self.assertEqual(imm_r.status_code, 200)
            self.assertNotContains(imm_r, 'bi-trash')
        dash_r = admin_client.get(reverse('dashboard:index'))
        self.assertEqual(dash_r.status_code, 200)
        self.assertNotContains(dash_r, 'mpls_tab_')
        self.assertContains(dash_r, 'railway.js?v=20261210c')
        for url in shared_pages_with_delete:
            r = v_client.get(url)
            self.assertIn(r.status_code, (200, 403))
            if r.status_code == 200:
                self.assertNotContains(r, 'bi-trash', msg_prefix=f'Viewer should not see delete icon on {url}')

        # 2. Viewer MUST get 403 on every delete endpoint
        delete_urls = [
            reverse('accounts:user_delete', args=[extra_user.pk]),
            reverse('divisions:city_delete', args=[city.pk]),
            reverse('divisions:division_delete', args=[extra_div.pk]),
            reverse('departments:department_delete', args=[extra_dept.pk]),
            reverse('railway_lines:line_delete', args=[extra_line.pk]),
            reverse('railway_lines:storage_delete', args=[extra_store.pk]),
            reverse('inventory:category_delete', args=[extra_cat.pk]),
            reverse('inventory:item_delete', args=[item_del.pk]),
            reverse('inventory:ledger_delete', args=[item_del.ledger_entries.first().pk]),
            reverse('outgoing:issue_delete', args=[out.pk]),
            reverse('inward:receipt_delete', args=[inw.pk]),
            reverse('returns:return_delete', args=[ret.pk]),
            reverse('transfers:transfer_delete', args=[trf.pk]),
            reverse('reports:report_delete', args=[rpt.pk]),
            reverse('imports_exports:import_delete', args=[imp_log.batch_id]),
            reverse('audit:log_delete', args=[act_log.pk]),
        ]
        for url in delete_urls:
            self.assertEqual(v_client.post(url).status_code, 403, f'Viewer must get 403 on {url}')

        # 3. Admin GET must return 405 Method Not Allowed on delete endpoints
        for url in delete_urls:
            self.assertEqual(admin_client.get(url).status_code, 405, f'GET must return 405 on {url}')

        # 4. Protected delete checks & step-by-step stock-safe deletion
        # Cannot delete self
        admin_client.post(reverse('accounts:user_delete', args=[self.admin.pk]))
        self.assertTrue(CustomUser.objects.filter(pk=self.admin.pk).exists())
        # Delete extra user
        self.assertEqual(admin_client.post(reverse('accounts:user_delete', args=[extra_user.pk])).status_code, 302)
        self.assertFalse(CustomUser.objects.filter(pk=extra_user.pk).exists())

        # Cannot delete item while transactions exist
        admin_client.post(reverse('inventory:item_delete', args=[item_del.pk]))
        self.assertTrue(InventoryItem.objects.filter(pk=item_del.pk).exists())

        # Cannot delete outgoing issue while linked return exists
        admin_client.post(reverse('outgoing:issue_delete', args=[out.pk]))
        self.assertTrue(OutgoingIssue.objects.filter(pk=out.pk).exists())

        # Delete return -> faulty=0, issued=4, out.quantity_returned=0
        self.assertEqual(admin_client.post(reverse('returns:return_delete', args=[ret.pk])).status_code, 302)
        self.assertFalse(ReturnedFaultyItem.objects.filter(pk=ret.pk).exists())
        item_del.refresh_from_db()
        out.refresh_from_db()
        self.assertEqual(item_del.faulty_quantity, 0)
        self.assertEqual(item_del.issued_quantity, 4)
        self.assertEqual(out.quantity_returned, 0)

        # Delete outgoing issue -> issued=0, available=12
        self.assertEqual(admin_client.post(reverse('outgoing:issue_delete', args=[out.pk])).status_code, 302)
        self.assertFalse(OutgoingIssue.objects.filter(pk=out.pk).exists())
        item_del.refresh_from_db()
        self.assertEqual(item_del.issued_quantity, 0)
        self.assertEqual(item_del.available_quantity, 12)

        # Delete received transfer -> destination loses 3, source gains 3 (available=15)
        dest_item = trf.destination_inventory_item
        self.assertEqual(admin_client.post(reverse('transfers:transfer_delete', args=[trf.pk])).status_code, 302)
        self.assertFalse(InterDivisionTransfer.objects.filter(pk=trf.pk).exists())
        item_del.refresh_from_db()
        dest_item.refresh_from_db()
        self.assertEqual(item_del.available_quantity, 15)
        self.assertEqual(dest_item.available_quantity, 0)

        # Delete inward receipt -> available=10
        self.assertEqual(admin_client.post(reverse('inward:receipt_delete', args=[inw.pk])).status_code, 302)
        self.assertFalse(InwardReceipt.objects.filter(pk=inw.pk).exists())
        item_del.refresh_from_db()
        self.assertEqual(item_del.available_quantity, 10)

        # Immutable StockLedger entries cannot be deleted even by Admin
        one_ledger = item_del.ledger_entries.first()
        self.assertEqual(admin_client.post(reverse('inventory:ledger_delete', args=[one_ledger.pk])).status_code, 403)
        self.assertTrue(StockLedger.objects.filter(pk=one_ledger.pk).exists())

        # Cannot delete inward receipt if posted stock was already issued out
        inw_blocked = record_inward_receipt(
            InwardReceipt(
                inventory_item=item_del,
                item_category=extra_cat,
                inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
                quantity_received=2,
                received_from='Vendor Q',
                receiving_division=self.div_a,
                department=self.dept_a,
                receiving_location='Delhi Store',
                reason_for_receiving='Test guard',
                inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            ),
            user=self.admin,
        )
        inspect_inward_receipt(inw_blocked.pk, inspection_status=InwardReceipt.InspectionStatus.APPROVED, user=self.admin)
        out_consume = issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=item_del,
                quantity_issued=11,
                recipient_name='Consumer',
                employee_id='EMP-901',
                division=self.div_a,
                department=self.dept_a,
                purpose_of_issue='Consume stock',
            ),
            user=self.admin,
        )
        admin_client.post(reverse('inward:receipt_delete', args=[inw_blocked.pk]))
        self.assertTrue(InwardReceipt.objects.filter(pk=inw_blocked.pk).exists())
        admin_client.post(reverse('outgoing:issue_delete', args=[out_consume.pk]))
        admin_client.post(reverse('inward:receipt_delete', args=[inw_blocked.pk]))
        self.assertFalse(InwardReceipt.objects.filter(pk=inw_blocked.pk).exists())

        # Serialized received transfer delete reverts ownership to sending division
        ser_trf = create_inter_division_transfer(
            InterDivisionTransfer(
                inventory_item=self.serialized,
                quantity_transferred=1,
                sending_division=self.div_a,
                sending_department=self.dept_a,
                sending_location='Delhi Store',
                receiving_division=self.div_b,
                receiving_department=self.dept_b,
                receiving_location='Mumbai Store',
                transfer_reason='Test serialized revert',
            ),
            user=self.admin,
        )
        approve_inter_division_transfer(ser_trf.pk, user=self.admin)
        dispatch_inter_division_transfer(ser_trf.pk, user=self.admin)
        receive_inter_division_transfer(ser_trf.pk, user=self.admin)
        self.serialized.refresh_from_db()
        self.assertEqual(self.serialized.division_id, self.div_b.id)
        admin_client.post(reverse('transfers:transfer_delete', args=[ser_trf.pk]))
        self.assertFalse(InterDivisionTransfer.objects.filter(pk=ser_trf.pk).exists())
        self.serialized.refresh_from_db()
        self.assertEqual(self.serialized.division_id, self.div_a.id)
        self.assertEqual(self.serialized.available_quantity, 1)

        self.assertEqual(admin_client.post(reverse('inventory:item_delete', args=[dest_item.pk])).status_code, 302)
        self.assertFalse(InventoryItem.objects.filter(pk=dest_item.pk).exists())
        self.assertEqual(admin_client.post(reverse('inventory:item_delete', args=[item_del.pk])).status_code, 302)
        self.assertFalse(InventoryItem.objects.filter(pk=item_del.pk).exists())

        # Delete unused category
        self.assertEqual(admin_client.post(reverse('inventory:category_delete', args=[extra_cat.pk])).status_code, 302)
        self.assertFalse(ItemCategory.objects.filter(pk=extra_cat.pk).exists())

        # Cannot delete city while extra_div exists; delete storage, line, dept, div, then city
        admin_client.post(reverse('divisions:city_delete', args=[city.pk]))
        self.assertTrue(City.objects.filter(pk=city.pk).exists())
        admin_client.post(reverse('divisions:division_delete', args=[extra_div.pk]))
        self.assertTrue(Division.objects.filter(pk=extra_div.pk).exists())

        self.assertEqual(admin_client.post(reverse('railway_lines:storage_delete', args=[extra_store.pk])).status_code, 302)
        self.assertFalse(StorageLocation.objects.filter(pk=extra_store.pk).exists())
        self.assertEqual(admin_client.post(reverse('railway_lines:line_delete', args=[extra_line.pk])).status_code, 302)
        self.assertFalse(RailwayLine.objects.filter(pk=extra_line.pk).exists())
        self.assertEqual(admin_client.post(reverse('departments:department_delete', args=[extra_dept.pk])).status_code, 302)
        self.assertFalse(Department.objects.filter(pk=extra_dept.pk).exists())
        self.assertEqual(admin_client.post(reverse('divisions:division_delete', args=[extra_div.pk])).status_code, 302)
        self.assertFalse(Division.objects.filter(pk=extra_div.pk).exists())
        self.assertEqual(admin_client.post(reverse('divisions:city_delete', args=[city.pk])).status_code, 302)
        self.assertFalse(City.objects.filter(pk=city.pk).exists())

        # Delete report, import log; immutable activity log delete returns 403
        self.assertEqual(admin_client.post(reverse('reports:report_delete', args=[rpt.pk])).status_code, 302)
        self.assertFalse(GeneratedReport.objects.filter(pk=rpt.pk).exists())
        self.assertEqual(admin_client.post(reverse('imports_exports:import_delete', args=[imp_log.batch_id])).status_code, 302)
        self.assertFalse(ExcelImportLog.objects.filter(pk=imp_log.pk).exists())
        self.assertEqual(admin_client.post(reverse('audit:log_delete', args=[act_log.pk])).status_code, 403)
        self.assertTrue(ActivityLog.objects.filter(pk=act_log.pk).exists())

    def test_merged_divisions_cities_and_inventory_categories_workflows(self):
        """Verifies unified Divisions & Cities and Inventory & Categories workspaces, quick-create APIs, and lookup APIs."""
        admin_client = Client()
        admin_client.force_login(self.admin)
        viewer_client = Client()
        viewer_client.force_login(self.viewer)

        # 1. Unified sidebar entries on dashboard
        dash_resp = admin_client.get(reverse('dashboard:index'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, 'Territories &amp; Cities')
        self.assertContains(dash_resp, 'Inventory &amp; Categories')
        self.assertNotContains(dash_resp, '<span>City Management</span>')
        self.assertNotContains(dash_resp, '<span>Category Management</span>')

        # 2. Merged Divisions & Cities workspace on both division_list and city_list
        city_del = City.objects.create(name='New Delhi', code='DEL', state='Delhi')
        self.div_a.city = city_del
        self.div_a.save(update_fields=['city'])

        div_page = admin_client.get(reverse('divisions:division_list'))
        self.assertEqual(div_page.status_code, 200)
        self.assertContains(div_page, 'tabPaneDivisions')
        self.assertContains(div_page, 'tabPaneCities')
        self.assertContains(div_page, 'New Delhi')

        city_page = admin_client.get(reverse('divisions:city_list'))
        self.assertEqual(city_page.status_code, 200)
        self.assertEqual(city_page.context['active_tab'], 'cities')
        self.assertContains(city_page, 'tabPaneCities')
        self.assertContains(city_page, 'Northern Division')

        # 3. Merged Inventory & Categories workspace on both item_list and category_list
        inv_page = admin_client.get(reverse('inventory:item_list'))
        self.assertEqual(inv_page.status_code, 200)
        self.assertContains(inv_page, 'tabPaneItems')
        self.assertContains(inv_page, 'tabPaneCategories')
        self.assertContains(inv_page, 'Stock Ledger')

        cat_page = admin_client.get(reverse('inventory:category_list'))
        self.assertEqual(cat_page.status_code, 200)
        self.assertEqual(cat_page.context['active_tab'], 'categories')
        self.assertContains(cat_page, 'tabPaneCategories')
        self.assertContains(cat_page, 'Signaling')

        # City filter on inventory:item_list works
        city_filtered = admin_client.get(reverse('inventory:item_list') + f'?city={city_del.pk}')
        self.assertEqual(city_filtered.status_code, 200)
        self.assertContains(city_filtered, 'Axle Counter Board')

        # 4. Quick-create APIs respect RBAC and return JSON
        self.assertEqual(
            viewer_client.post(reverse('divisions:city_quick_create'), {'name': 'Pune'}).status_code,
            403,
        )
        self.assertEqual(
            viewer_client.post(reverse('inventory:category_quick_create'), {'name': 'OFC', 'code': 'OFC'}).status_code,
            403,
        )

        qc_city = admin_client.post(
            reverse('divisions:city_quick_create'),
            {'name': 'Lucknow', 'code': 'LKO', 'state': 'Uttar Pradesh', 'is_active': 'on'},
        )
        self.assertEqual(qc_city.status_code, 201)
        self.assertEqual(qc_city.json()['name'], 'Lucknow')
        self.assertTrue(City.objects.filter(name='Lucknow', code='LKO').exists())

        # Duplicate quick-create rejected with 400
        dup_city = admin_client.post(reverse('divisions:city_quick_create'), {'name': 'Lucknow'})
        self.assertEqual(dup_city.status_code, 400)

        qc_cat = admin_client.post(
            reverse('inventory:category_quick_create'),
            {'name': 'MPLS Core', 'code': 'MPLS', 'description': 'Core routing', 'is_active': 'on'},
        )
        self.assertEqual(qc_cat.status_code, 201)
        self.assertEqual(qc_cat.json()['code'], 'MPLS')
        self.assertTrue(ItemCategory.objects.filter(code='MPLS').exists())

        # 5. Live lookup APIs for transaction forms
        item_info = viewer_client.get(reverse('inventory:item_info_api') + f'?item_id={self.consumable.pk}')
        self.assertEqual(item_info.status_code, 200)
        self.assertEqual(item_info.json()['inventory_id'], self.consumable.inventory_id)
        self.assertEqual(item_info.json()['division_id'], self.div_a.pk)

        issue = issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=self.consumable,
                quantity_issued=3,
                recipient_name='A. Roy',
                employee_id='EMP-API-1',
                division=self.div_a,
                department=self.dept_a,
                purpose_of_issue='API test',
            ),
            user=self.admin,
        )
        issue_info = viewer_client.get(reverse('outgoing:issue_info_api') + f'?issue_id={issue.pk}')
        self.assertEqual(issue_info.status_code, 200)
        self.assertEqual(issue_info.json()['remaining_quantity'], 3)
        self.assertEqual(issue_info.json()['returned_by_name'], 'A. Roy')


