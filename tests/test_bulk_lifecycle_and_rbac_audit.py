import shutil
import tempfile
from datetime import date

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import ActivityLog
from departments.models import Department
from divisions.models import City, Division
from inventory.models import InventoryAttachment, InventoryDeviceSerial, InventoryItem, ItemCategory
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from railway_lines.models import RailwayLine, StorageLocation
from reports.models import GeneratedReport
from returns.models import ReturnedFaultyItem
from transfers.models import InterDivisionTransfer

User = get_user_model()

VALID_PDF = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< >>\n%%EOF\n'
VALID_JPG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9'
VALID_PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82'


class FullAppLifecycleAndRBACAuditTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._temp_media = tempfile.mkdtemp(prefix='rcil_ims_audit_media_')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._temp_media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self._media_override = override_settings(MEDIA_ROOT=self._temp_media)
        self._media_override.enable()
        self.addCleanup(self._media_override.disable)

        self.admin = User.objects.create_user(
            username='audit_admin',
            email='audit_admin@railways.gov.in',
            password='StrongPassword!123',
            role='ADMIN',
            first_name='Audit',
            last_name='Admin',
            employee_id='EMP-AUD-01',
            designation='Chief NOC Engineer',
            is_staff=True,
            is_superuser=True,
        )
        self.viewer = User.objects.create_user(
            username='audit_viewer',
            email='audit_viewer@railways.gov.in',
            password='StrongPassword!123',
            role='VIEWER',
            first_name='Read',
            last_name='Viewer',
            employee_id='EMP-AUD-02',
            designation='NOC Operator',
        )

        self.city_a = City.objects.create(name='Lucknow', code='LKO', state='UP', remarks='Hub LKO')
        self.city_b = City.objects.create(name='Kanpur', code='CNB', state='UP', remarks='Hub CNB')
        self.div_a = Division.objects.create(
            division_name='Lucknow Territory',
            division_code='LKO-TER',
            railway_zone='NR-LKO-SEC',
            city=self.city_a,
            location='Hazratganj DRM Office',
            in_charge='S. Kumar',
            contact_email='lko@railways.gov.in',
            contact_number='0522-2200100',
            remarks='Primary Northern Territory',
        )
        self.div_b = Division.objects.create(
            division_name='Kanpur Territory',
            division_code='CNB-TER',
            railway_zone='NCR-CNB-SEC',
            city=self.city_b,
            location='Kanpur Central',
            in_charge='R. Verma',
            contact_email='cnb@railways.gov.in',
            contact_number='0512-2300200',
        )
        self.dept_a = Department.objects.create(
            department_name='MPLS Core NOC',
            department_code='MPLS',
            division=self.div_a,
            in_charge='P. Sharma',
            contact_email='mpls@railways.gov.in',
            contact_number='9811001122',
            contact_details='Control Room Floor 2',
            remarks='24x7 NOC team',
        )
        self.dept_b = Department.objects.create(
            department_name='Optical Transmission',
            department_code='OFC',
            division=self.div_b,
            in_charge='M. Ali',
        )
        self.line_a = RailwayLine.objects.create(
            line_name='Lucknow - Moradabad Main',
            line_code='LKO-MB',
            division=self.div_a,
            department=self.dept_a,
            station_location='Lucknow Jn',
            inventory_purpose='Backbone OFC & MPLS',
            remarks='High-capacity corridor',
        )
        self.store_a = StorageLocation.objects.create(
            name='LKO Central Depot',
            code='LKO-DEP',
            division=self.div_a,
            department=self.dept_a,
            railway_line=self.line_a,
            station_name='Lucknow Jn',
            rack_bin_info='Rack A-12 / Bin 4',
            in_charge='J. Das',
            remarks='Climate controlled NOC rack store',
        )
        self.store_b = StorageLocation.objects.create(
            name='CNB Core Store',
            code='CNB-DEP',
            division=self.div_b,
            department=self.dept_b,
            station_name='Kanpur Central',
        )
        self.cat = ItemCategory.objects.create(name='MPLS Routers', code='MPLS-RTR')

    def _read_and_close(self, response):
        body = b''.join(response.streaming_content)
        for closer in getattr(response, '_resource_closers', []):
            closer()
        response._resource_closers.clear()
        return body

    def test_bulk_inventory_master_serial_attachments_edit_and_preservation(self):
        self.client.force_login(self.admin)

        # Page 1 GET shows PO Document, Device Serial Number, and keeps Master Serial hidden until qty > 1
        add_html = self.client.get(reverse('inventory:item_create')).content.decode()
        self.assertIn('PO Document (PDF / JPG / JPEG)', add_html)
        self.assertIn('id_device_serial_number', add_html)
        self.assertRegex(add_html, r'd-none"\s+id="masterSerialFieldGroup"')

        # Page 1: Add Inventory with qty=5, master serial, purchase date, warranty details & 2 attachments + PO
        po_file = SimpleUploadedFile('po_bulk_10.pdf', VALID_PDF, content_type='application/pdf')
        att1 = SimpleUploadedFile('spec_sheet.pdf', VALID_PDF, content_type='application/pdf')
        att2 = SimpleUploadedFile('cabinet_photo.jpg', VALID_JPG, content_type='image/jpeg')

        create_resp = self.client.post(reverse('inventory:item_create'), {
            'item_name': 'Juniper MX204 Core Router',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': '',
            'master_serial_number': 'MASTER-001',
            'part_number': 'PART-MX204',
            'manufacturer': 'Juniper Networks',
            'model_number': 'MX204-HW',
            'unit_of_measurement': 'Nos',
            'initial_quantity': 5,
            'minimum_stock_level': 1,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'storage_location': self.store_a.pk,
            'station_location': 'LKO NOC Rack 1',
            'railway_zone': 'NR-LKO-SEC',
            'vendor_name': 'NetCom Solutions India',
            'purchase_order_number': 'PO/LKO/2026/901',
            'purchase_date': '2026-04-10',
            'warranty_expiry_date': '2029-04-10',
            'warranty_details': '3 Years OEM Next-Business-Day Replacement',
            'inventory_condition': InventoryItem.Condition.NEW,
            'remarks': 'Initial core router deployment batch',
            'purchase_order_document': po_file,
            'attachments': [att1, att2],
        })

        item = InventoryItem.objects.get(item_name='Juniper MX204 Core Router')
        serial_url = reverse('inventory:item_serial_entry', kwargs={'pk': item.pk})
        self.assertRedirects(create_resp, serial_url)
        self.assertEqual(item.master_serial_number, 'MASTER-001')
        self.assertEqual(item.purchase_date, date(2026, 4, 10))
        self.assertEqual(item.warranty_details, '3 Years OEM Next-Business-Day Replacement')
        self.assertEqual(item.attachments.count(), 2)

        # Page 2: Renders common Master Serial Number + 5 rows with Device Serial Number & Serial Number
        p2_html = self.client.get(serial_url).content.decode()
        self.assertIn('MASTER-001', p2_html)
        self.assertIn('Serial Number <span class="text-danger">*</span>', p2_html)
        for i in range(1, 6):
            self.assertIn(f'Device Serial Number {i}', p2_html)
            self.assertIn(f'Serial Number {i}', p2_html)

        # Duplicate Device Serial Number across units must be rejected cleanly
        dup_dev_resp = self.client.post(serial_url, {
            'master_serial_number': 'MASTER-001-REV',
            'device_serial_1': 'DEV-DUP',
            'device_serial_2': 'dev-dup',
            'device_serial_3': 'DEV-003',
            'device_serial_4': 'DEV-004',
            'device_serial_5': 'DEV-005',
            'serial_1': 'DEVICE-001',
            'serial_2': 'DEVICE-002',
            'serial_3': 'DEVICE-003',
            'serial_4': 'DEVICE-004',
            'serial_5': 'DEVICE-005',
        })
        self.assertEqual(dup_dev_resp.status_code, 200)
        self.assertEqual(item.device_serials.count(), 0)

        p2_post = self.client.post(serial_url, {
            'master_serial_number': 'MASTER-001-REV',
            'device_serial_1': 'DEV-LKO-001',
            'device_serial_2': 'DEV-LKO-002',
            'device_serial_3': 'DEV-LKO-003',
            'device_serial_4': 'DEV-LKO-004',
            'device_serial_5': 'DEV-LKO-005',
            'serial_1': 'DEVICE-001',
            'serial_2': 'DEVICE-002',
            'serial_3': 'DEVICE-003',
            'serial_4': 'DEVICE-004',
            'serial_5': 'DEVICE-005',
        })
        self.assertRedirects(p2_post, reverse('inventory:item_list'))
        item.refresh_from_db()
        self.assertEqual(item.master_serial_number, 'MASTER-001-REV')
        self.assertEqual(
            list(item.device_serials.order_by('unit_index').values_list('device_serial_number', 'serial_number')),
            [
                ('DEV-LKO-001', 'DEVICE-001'),
                ('DEV-LKO-002', 'DEVICE-002'),
                ('DEV-LKO-003', 'DEVICE-003'),
                ('DEV-LKO-004', 'DEVICE-004'),
                ('DEV-LKO-005', 'DEVICE-005'),
            ],
        )
        # Verify InventoryDeviceSerial has updated_at persisted in PostgreSQL
        first_sn = item.device_serials.get(unit_index=1)
        orig_created_at = first_sn.created_at
        self.assertIsNotNone(first_sn.updated_at)

        # Detail view displays ALL submitted fields, attachments & download links
        detail_url = reverse('inventory:item_detail', kwargs={'pk': item.pk})
        detail_html = self.client.get(detail_url).content.decode()
        for expected_text in [
            item.inventory_id,
            'Juniper MX204 Core Router',
            'MPLS Routers',
            'MASTER-001-REV',
            'PO Document',
            'DEV-LKO-001',
            'DEV-LKO-005',
            'DEVICE-001',
            'DEVICE-005',
            'NetCom Solutions India',
            'PO/LKO/2026/901',
            '2026-04-10',
            '2029-04-10',
            '3 Years OEM Next-Business-Day Replacement',
            'Lucknow Territory',
            'NR-LKO-SEC',
            'Initial core router deployment batch',
            'spec_sheet.pdf',
            'cabinet_photo.jpg',
            '?download=1',
            'audit_admin',
        ]:
            self.assertIn(expected_text, detail_html)

        # Verify download endpoint works with Content-Disposition attachment
        first_att = item.attachments.order_by('id').first()
        dl_resp = self.client.get(f"{first_att.file.url}?download=1")
        self.assertEqual(dl_resp.status_code, 200)
        self.assertIn('attachment;', dl_resp.headers.get('Content-Disposition', ''))
        self._read_and_close(dl_resp)

        # Edit GET populates all saved values
        edit_url = reverse('inventory:item_edit', kwargs={'pk': item.pk})
        edit_html = self.client.get(edit_url).content.decode()
        self.assertIn('value="MASTER-001-REV"', edit_html)
        self.assertIn('value="2026-04-10"', edit_html)
        self.assertIn('value="3 Years OEM Next-Business-Day Replacement"', edit_html)
        self.assertIn('value="5"', edit_html)
        self.assertIn('spec_sheet.pdf', edit_html)

        # Admin edits item: update metadata, remove ONLY cabinet_photo, preserve spec_sheet, add manual.png, increase qty 5 -> 6
        att3 = SimpleUploadedFile('manual_diagram.png', VALID_PNG, content_type='image/png')
        edit_post = self.client.post(edit_url, {
            'item_name': 'Juniper MX204 Core Router v2',
            'item_description': 'Updated description',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': '',
            'master_serial_number': 'MASTER-001-V2',
            'part_number': 'PART-MX204-V2',
            'manufacturer': 'Juniper Networks',
            'model_number': 'MX204-HW',
            'unit_of_measurement': 'Nos',
            'quantity': 6,
            'minimum_stock_level': 2,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'storage_location': self.store_a.pk,
            'station_location': 'LKO NOC Rack 2',
            'railway_zone': 'NR-LKO-SEC',
            'vendor_name': 'NetCom Solutions Updated',
            'purchase_order_number': 'PO/LKO/2026/999',
            'purchase_date': '2026-05-01',
            'warranty_expiry_date': '2030-05-01',
            'warranty_details': '4 Years Comprehensive OEM SLA',
            'inventory_condition': InventoryItem.Condition.NEW,
            'remarks': 'Expanded lot with Rack 2 unit',
            'remove_attachment_ids': [att_obj.pk for att_obj in [item.attachments.get(title='cabinet_photo.jpg')]],
            'attachments': [att3],
        })
        self.assertRedirects(edit_post, serial_url)
        item.refresh_from_db()
        self.assertEqual(item.total_quantity, 6)
        self.assertEqual(item.available_quantity, 6)
        self.assertEqual(item.master_serial_number, 'MASTER-001-V2')
        self.assertEqual(item.purchase_date, date(2026, 5, 1))
        # Untouched spec_sheet & PO preserved; cabinet_photo removed; manual_diagram added
        self.assertTrue(bool(item.purchase_order_document))
        titles = sorted(item.attachments.values_list('title', flat=True))
        self.assertEqual(titles, ['manual_diagram.png', 'spec_sheet.pdf'])

        # Existing 5 serials preserved in-place; swap #1 and #2 (both device & serial) + fill #6 safely without IntegrityError!
        swap_post = self.client.post(serial_url, {
            'master_serial_number': 'MASTER-001-V2',
            'device_serial_1': 'DEV-LKO-002',
            'device_serial_2': 'DEV-LKO-001',
            'device_serial_3': 'DEV-LKO-003',
            'device_serial_4': 'DEV-LKO-004',
            'device_serial_5': 'DEV-LKO-005',
            'device_serial_6': 'DEV-LKO-006',
            'serial_1': 'DEVICE-002',
            'serial_2': 'DEVICE-001',
            'serial_3': 'DEVICE-003',
            'serial_4': 'DEVICE-004',
            'serial_5': 'DEVICE-005',
            'serial_6': 'DEVICE-006',
        })
        self.assertRedirects(swap_post, reverse('inventory:item_list'))
        first_sn.refresh_from_db()
        self.assertEqual(first_sn.created_at, orig_created_at)
        self.assertEqual(
            list(item.device_serials.order_by('unit_index').values_list('device_serial_number', 'serial_number')),
            [
                ('DEV-LKO-002', 'DEVICE-002'),
                ('DEV-LKO-001', 'DEVICE-001'),
                ('DEV-LKO-003', 'DEVICE-003'),
                ('DEV-LKO-004', 'DEVICE-004'),
                ('DEV-LKO-005', 'DEVICE-005'),
                ('DEV-LKO-006', 'DEVICE-006'),
            ],
        )

        # Reducing qty back 6 -> 5 must NOT accidentally delete DEVICE-006!
        shrink_post = self.client.post(edit_url, {
            'item_name': item.item_name,
            'item_description': item.item_description,
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': '',
            'master_serial_number': 'MASTER-001-V2',
            'part_number': item.part_number,
            'manufacturer': item.manufacturer,
            'model_number': item.model_number,
            'unit_of_measurement': item.unit_of_measurement,
            'quantity': 5,
            'minimum_stock_level': 2,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'storage_location': self.store_a.pk,
            'station_location': item.station_location,
            'railway_zone': item.railway_zone,
            'vendor_name': item.vendor_name,
            'purchase_order_number': item.purchase_order_number,
            'purchase_date': '2026-05-01',
            'warranty_expiry_date': '2030-05-01',
            'warranty_details': item.warranty_details,
            'inventory_condition': InventoryItem.Condition.NEW,
            'remarks': item.remarks,
        })
        self.assertRedirects(shrink_post, detail_url)
        item.refresh_from_db()
        self.assertEqual(item.total_quantity, 5)
        self.assertEqual(item.device_serials.count(), 6)

        # Direct detail-page attachment upload & delete + RBAC Viewer block check
        extra_att = SimpleUploadedFile('note.txt', b'Release note content', content_type='text/plain')
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(reverse('inventory:attachment_add', args=[item.pk]), {'attachments': extra_att}).status_code, 403)
        self.assertEqual(self.client.get(edit_url).status_code, 403)

        # Viewer reads updated details & downloads manual_diagram.png
        v_detail = self.client.get(detail_url)
        self.assertEqual(v_detail.status_code, 200)
        v_html = v_detail.content.decode()
        self.assertIn('Juniper MX204 Core Router v2', v_html)
        self.assertIn('MASTER-001-V2', v_html)
        self.assertIn('4 Years Comprehensive OEM SLA', v_html)
        self.assertIn('manual_diagram.png', v_html)
        self.assertNotIn('Delete Attachment', v_html)

        # Admin uploads & deletes single attachment on Detail page
        self.client.force_login(self.admin)
        fresh_att = SimpleUploadedFile('note.txt', b'Release note content', content_type='text/plain')
        self.assertRedirects(
            self.client.post(reverse('inventory:attachment_add', args=[item.pk]), {'attachments': fresh_att}),
            detail_url,
        )
        note_obj = item.attachments.get(title='note.txt')
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(reverse('inventory:attachment_delete', args=[item.pk, note_obj.pk])).status_code, 403)
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.post(reverse('inventory:attachment_delete', args=[item.pk, note_obj.pk])), detail_url)
        self.assertFalse(InventoryAttachment.objects.filter(pk=note_obj.pk).exists())

        # Verify session persistence across logout -> login
        self.client.logout()
        self.assertTrue(self.client.login(username='audit_viewer', password='StrongPassword!123'))
        persist_html = self.client.get(detail_url).content.decode()
        self.assertIn('Juniper MX204 Core Router v2', persist_html)
        self.assertIn('PO/LKO/2026/999', persist_html)

    def test_transaction_and_master_modules_edit_detail_and_rbac_audit(self):
        self.client.force_login(self.admin)

        # Base consumable item (qty=30)
        self.client.post(reverse('inventory:item_create'), {
            'item_name': 'SFP-10G-LR Optical Module',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.CONSUMABLE,
            'unit_of_measurement': 'Nos',
            'initial_quantity': 30,
            'minimum_stock_level': 5,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'storage_location': self.store_a.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
        })
        item = InventoryItem.objects.get(item_name='SFP-10G-LR Optical Module')

        # 1. INWARD: Add -> View -> Edit -> Update -> View Updated + Doc Replace + Inspect + Post-Inspect Edit
        inw_po = SimpleUploadedFile('inw_po1.pdf', VALID_PDF, content_type='application/pdf')
        self.client.post(reverse('inward:receipt_create'), {
            'inventory_item': item.pk,
            'inward_type': InwardReceipt.InwardType.NEW_PURCHASE,
            'quantity_received': 10,
            'inspection_status': InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            'accepted_quantity': 0,
            'received_from': 'OEM Warehouse',
            'supplier_vendor': 'Tejas Vendor',
            'purchase_order_number': 'PO-INW-01',
            'receiving_division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'receiving_location': 'LKO Depot',
            'received_date': str(timezone.localdate()),
            'reason_for_receiving': 'Stock replenishment',
            'item_condition': InventoryItem.Condition.NEW,
            'supporting_document': inw_po,
            'remarks': 'Initial uninspected arrival',
        })
        receipt = InwardReceipt.objects.get(inventory_item=item)
        inw_edit_url = reverse('inward:receipt_edit', args=[receipt.pk])
        self.assertIn('PO-INW-01', self.client.get(inw_edit_url).content.decode())

        # Edit unposted inward qty 10 -> 12 & preserve PO doc when empty upload & unchecked remove
        edit_inw_resp = self.client.post(inw_edit_url, {
            'item_category': self.cat.pk,
            'inward_type': InwardReceipt.InwardType.NEW_PURCHASE,
            'quantity_received': 12,
            'received_from': 'OEM Central Depot',
            'source_location': 'Delhi Factory',
            'supplier_vendor': 'Tejas Vendor Updated',
            'purchase_order_number': 'PO-INW-02',
            'invoice_number': 'INV-900',
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'receiving_location': 'LKO Main Store',
            'received_date': str(timezone.localdate()),
            'reason_for_receiving': 'Updated lot size',
            'item_condition': InventoryItem.Condition.NEW,
            'remarks': 'Edited before inspection',
        })
        self.assertRedirects(edit_inw_resp, reverse('inward:receipt_detail', args=[receipt.pk]))
        receipt.refresh_from_db()
        self.assertEqual(receipt.quantity_received, 12)
        self.assertEqual(receipt.purchase_order_number, 'PO-INW-02')
        self.assertTrue(bool(receipt.supporting_document))

        # Inspect to APPROVED -> stock_posted=True (available becomes 42), then Edit remarks/invoice post-approval cleanly
        self.client.post(reverse('inward:receipt_inspect', args=[receipt.pk]), {
            'inspection_status': InwardReceipt.InspectionStatus.APPROVED,
            'accepted_quantity': 12,
            'remarks': 'QC Passed',
        })
        item.refresh_from_db()
        self.assertEqual(item.available_quantity, 42)
        inw_detail_html = self.client.get(reverse('inward:receipt_detail', args=[receipt.pk])).content.decode()
        self.assertIn('Inspected By / At', inw_detail_html)
        self.assertIn('audit_admin', inw_detail_html)

        # 2. OUTGOING: Add with serial + challan -> Edit metadata & replace challan -> View updated
        challan1 = SimpleUploadedFile('ch1.jpg', VALID_JPG, content_type='image/jpeg')
        challan2 = SimpleUploadedFile('ch2.pdf', VALID_PDF, content_type='application/pdf')
        self.client.post(reverse('outgoing:issue_create'), {
            'inventory_item': item.pk,
            'serial_number': 'BATCH-SFP-A1',
            'quantity_issued': 5,
            'recipient_name': 'Ajay Verma',
            'employee_id': 'EMP-100',
            'email': 'ajay@railways.gov.in',
            'mobile_number': '9900112233',
            'designation': 'SSE',
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'station_location': 'Alambagh',
            'issue_date': str(timezone.localdate()),
            'purpose_of_issue': 'Ring link upgrade',
            'status': OutgoingIssue.Status.ISSUED,
            'delivery_challan_document': challan1,
            'handover_remarks': 'Handed over in seal',
        })
        issue = OutgoingIssue.objects.get(inventory_item=item)
        out_edit_url = reverse('outgoing:issue_edit', args=[issue.pk])
        self.assertIn('Ajay Verma', self.client.get(out_edit_url).content.decode())
        self.client.post(out_edit_url, {
            'serial_number': 'BATCH-SFP-A2',
            'recipient_name': 'Ajay Kumar Verma',
            'employee_id': 'EMP-100',
            'email': 'ajay.k@railways.gov.in',
            'mobile_number': '9900112299',
            'designation': 'Senior Section Engineer',
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'station_location': 'Charbagh NOC',
            'issue_date': str(timezone.localdate()),
            'purpose_of_issue': 'Ring link & POP expansion',
            'status': OutgoingIssue.Status.IN_USE,
            'delivery_challan_document': challan2,
            'handover_remarks': 'Challan updated to signed PDF',
        })
        issue.refresh_from_db()
        self.assertEqual(issue.recipient_name, 'Ajay Kumar Verma')
        self.assertEqual(issue.status, OutgoingIssue.Status.IN_USE)
        self.assertIn('ch2', issue.delivery_challan_document.name)
        out_detail_html = self.client.get(reverse('outgoing:issue_detail', args=[issue.pk])).content.decode()
        self.assertIn('Charbagh NOC', out_detail_html)
        self.assertIn('Last Updated', out_detail_html)

        # 3. RETURNS: Add -> Edit -> Transition (Ready for Reuse -> resolved_at visible)
        mrn1 = SimpleUploadedFile('mrn1.pdf', VALID_PDF, content_type='application/pdf')
        self.client.post(reverse('returns:return_create'), {
            'outgoing_issue': issue.pk,
            'inventory_item': item.pk,
            'serial_number': 'BATCH-SFP-A2',
            'return_source': ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            'returned_quantity': 2,
            'returned_by_name': 'Ajay Kumar Verma',
            'employee_id': 'EMP-100',
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'return_date': str(timezone.localdate()),
            'reason_for_return': ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
            'physical_condition': InventoryItem.Condition.FAULTY,
            'fault_description': 'LOS alarm intermittent',
            'supporting_document': mrn1,
            'final_remarks': 'Initial log',
        })
        ret = ReturnedFaultyItem.objects.get(inventory_item=item)
        ret_edit_url = reverse('returns:return_edit', args=[ret.pk])
        self.assertIn('LOS alarm intermittent', self.client.get(ret_edit_url).content.decode())
        self.client.post(ret_edit_url, {
            'serial_number': 'BATCH-SFP-A2',
            'returned_by_name': 'Ajay Kumar Verma',
            'employee_id': 'EMP-100',
            'email': 'ajay.k@railways.gov.in',
            'department': self.dept_a.pk,
            'railway_line': self.line_a.pk,
            'station_location': 'LKO Bench',
            'return_date': str(timezone.localdate()),
            'reason_for_return': ReturnedFaultyItem.ReturnReason.EXCESS_INVENTORY,
            'physical_condition': InventoryItem.Condition.GOOD,
            'fault_description': 'Tested ok; returned as excess spare',
            'final_remarks': 'MRN verified cleanly',
        })
        ret.refresh_from_db()
        self.assertEqual(ret.reason_for_return, ReturnedFaultyItem.ReturnReason.EXCESS_INVENTORY)
        self.assertTrue(bool(ret.supporting_document))
        self.client.post(reverse('returns:return_transition', args=[ret.pk]), {
            'new_status': ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
            'inspection_remarks': 'Optics clean',
            'final_remarks': 'Restocked to LKO store',
        })
        ret_detail_html = self.client.get(reverse('returns:return_detail', args=[ret.pk])).content.decode()
        self.assertIn('Resolved At', ret_detail_html)
        self.assertIn('Tested ok; returned as excess spare', ret_detail_html)
        self.assertIn('Restocked to LKO store', ret_detail_html)

        # 4. TRANSFERS: Add with receiving_storage_location + STR -> Detail -> Edit -> View updated
        str1 = SimpleUploadedFile('str1.pdf', VALID_PDF, content_type='application/pdf')
        self.client.post(reverse('transfers:transfer_create'), {
            'inventory_item': item.pk,
            'quantity_transferred': 4,
            'sending_division': self.div_a.pk,
            'sending_department': self.dept_a.pk,
            'sending_location': 'LKO Central Depot',
            'receiving_division': self.div_b.pk,
            'receiving_department': self.dept_b.pk,
            'receiving_location': 'CNB Store Room',
            'receiving_storage_location': self.store_b.pk,
            'transfer_date': str(timezone.localdate()),
            'transfer_reason': 'Kanpur ring capacity augmentation',
            'str_document': str1,
            'dispatch_remarks': 'Initial STR dispatch plan',
        })
        trf = InterDivisionTransfer.objects.get(inventory_item=item)
        trf_detail_html = self.client.get(reverse('transfers:transfer_detail', args=[trf.pk])).content.decode()
        self.assertIn('CNB Core Store', trf_detail_html)
        self.assertIn('Dispatched By', trf_detail_html)
        self.assertIn('Created By', trf_detail_html)

        trf_edit_url = reverse('transfers:transfer_edit', args=[trf.pk])
        self.assertIn('Kanpur ring capacity augmentation', self.client.get(trf_edit_url).content.decode())
        self.client.post(trf_edit_url, {
            'sending_department': self.dept_a.pk,
            'sending_location': 'LKO Central Depot',
            'receiving_department': self.dept_b.pk,
            'receiving_location': 'CNB POP Rack 3',
            'receiving_storage_location': self.store_b.pk,
            'transfer_date': str(timezone.localdate()),
            'transfer_reason': 'Urgent Kanpur core link backup',
            'dispatch_remarks': 'Updated courier waybill',
        })
        trf.refresh_from_db()
        self.assertEqual(trf.receiving_location, 'CNB POP Rack 3')
        self.assertTrue(bool(trf.str_document))

        # 5. Master Entity Details, StorageLocation, User Detail, Report Edit, Audit IP
        self.assertIn('0522-2200100', self.client.get(reverse('divisions:division_detail', args=[self.div_a.pk])).content.decode())
        self.assertIn('lko@railways.gov.in', self.client.get(reverse('divisions:division_detail', args=[self.div_a.pk])).content.decode())
        dept_html = self.client.get(reverse('departments:department_detail', args=[self.dept_a.pk])).content.decode()
        self.assertIn('9811001122', dept_html)
        self.assertIn('mpls@railways.gov.in', dept_html)
        self.assertIn('24x7 NOC team', dept_html)
        line_html = self.client.get(reverse('railway_lines:line_detail', args=[self.line_a.pk])).content.decode()
        self.assertIn('High-capacity corridor', line_html)
        store_html = self.client.get(reverse('railway_lines:storage_detail', args=[self.store_a.pk])).content.decode()
        self.assertIn('Rack A-12 / Bin 4', store_html)
        self.assertIn('SFP-10G-LR Optical Module', store_html)

        # Duplicate StorageLocation code fails cleanly with form validation instead of IntegrityError
        dup_store = self.client.post(reverse('railway_lines:storage_create'), {
            'division': self.div_a.pk,
            'name': 'Dup Store',
            'code': 'lko-dep',
            'is_active': 'on',
        })
        self.assertEqual(dup_store.status_code, 200)
        self.assertIn('already exists', dup_store.content.decode())

        # User detail + Profile identity + Report Edit + Audit IP
        user_det_html = self.client.get(reverse('accounts:user_detail', args=[self.viewer.pk])).content.decode()
        self.assertIn('NOC Operator', user_det_html)
        self.assertIn('EMP-AUD-02', user_det_html)

        rep = GeneratedReport.objects.create(
            report_type=GeneratedReport.ReportType.COMPLETE_INVENTORY,
            title='Monthly NOC Audit',
            filters_json={'division': str(self.div_a.pk)},
            row_count=1,
            generated_by=self.admin,
        )
        self.client.post(reverse('reports:report_edit', args=[rep.pk]), {
            'title': 'Monthly NOC Audit Final',
            'summary_notes': 'All core modules audited cleanly',
            'is_shared_with_viewers': 'on',
        })
        rep_html = self.client.get(reverse('reports:report_detail', args=[rep.pk])).content.decode()
        self.assertIn('All core modules audited cleanly', rep_html)
        self.assertIn('Shared with Viewers', rep_html)

        audit_html = self.client.get(reverse('audit:log_list')).content.decode()
        self.assertIn('IP Address', audit_html)

        # 6. Strict RBAC for Viewer across all Edit / Delete / Detail endpoints
        self.client.force_login(self.viewer)
        for url in [
            inw_edit_url,
            out_edit_url,
            ret_edit_url,
            trf_edit_url,
            reverse('reports:report_edit', args=[rep.pk]),
            reverse('accounts:user_detail', args=[self.viewer.pk]),
            reverse('inventory:item_delete', args=[item.pk]),
            reverse('divisions:division_edit', args=[self.div_a.pk]),
            reverse('departments:department_edit', args=[self.dept_a.pk]),
            reverse('railway_lines:line_edit', args=[self.line_a.pk]),
            reverse('railway_lines:storage_edit', args=[self.store_a.pk]),
        ]:
            self.assertEqual(self.client.get(url).status_code, 403, f'Viewer GET should be 403 on {url}')
            self.assertEqual(self.client.post(url, {}).status_code, 403, f'Viewer POST should be 403 on {url}')

        # Viewer CAN read details & download docs & see profile metadata & storage details
        self.assertEqual(self.client.get(reverse('railway_lines:storage_detail', args=[self.store_a.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('reports:report_detail', args=[rep.pk])).status_code, 200)
        prof_html = self.client.get(reverse('accounts:profile')).content.decode()
        self.assertIn('EMP-AUD-02', prof_html)
        self.assertIn('NOC Operator', prof_html)

    def test_single_unit_dual_serials_and_expansion_to_bulk(self):
        self.client.force_login(self.admin)

        # Create qty=1 item with both Serial Number and Device Serial Number (no Master Serial)
        resp = self.client.post(reverse('inventory:item_create'), {
            'item_name': 'Tejas TJ1400 Line Card',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': 'SN-TJ-001',
            'device_serial_number': 'DEV-TJ-001',
            'unit_of_measurement': 'Nos',
            'initial_quantity': 1,
            'minimum_stock_level': 0,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
        })
        item = InventoryItem.objects.get(item_name='Tejas TJ1400 Line Card')
        detail_url = reverse('inventory:item_detail', args=[item.pk])
        self.assertRedirects(resp, detail_url)
        self.assertEqual(item.serial_number, 'SN-TJ-001')
        self.assertEqual(item.device_serial_number, 'DEV-TJ-001')
        self.assertEqual(item.master_serial_number, '')

        # Visible on detail, inventory list search, search API, and item_info API
        detail_html = self.client.get(detail_url).content.decode()
        self.assertIn('SN-TJ-001', detail_html)
        self.assertIn('DEV-TJ-001', detail_html)
        list_html = self.client.get(reverse('inventory:item_list') + '?q=DEV-TJ-001').content.decode()
        self.assertIn('Tejas TJ1400 Line Card', list_html)
        api_json = self.client.get(reverse('inventory:item_search_api') + '?q=DEV-TJ-001').json()
        self.assertEqual(len(api_json['results']), 1)
        info_json = self.client.get(reverse('inventory:item_info_api') + f'?item_id={item.pk}').json()
        self.assertEqual(info_json['device_serial_number'], 'DEV-TJ-001')

        # Duplicate Device Serial Number rejected on new item
        dup_resp = self.client.post(reverse('inventory:item_create'), {
            'item_name': 'Dup Device Card',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': 'SN-TJ-999',
            'device_serial_number': 'dev-tj-001',
            'unit_of_measurement': 'Nos',
            'initial_quantity': 1,
            'minimum_stock_level': 0,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
        })
        self.assertEqual(dup_resp.status_code, 200)
        self.assertFalse(InventoryItem.objects.filter(item_name='Dup Device Card').exists())

        # Expanding qty 1 -> 3 preserves unit #1's device_serial_number + serial_number and enables Master Serial Number
        expand_resp = self.client.post(reverse('inventory:item_edit', args=[item.pk]), {
            'item_name': item.item_name,
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': 'SN-TJ-001',
            'device_serial_number': 'DEV-TJ-001',
            'master_serial_number': 'MASTER-TJ-LOT',
            'unit_of_measurement': 'Nos',
            'quantity': 3,
            'minimum_stock_level': 0,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
        })
        serial_url = reverse('inventory:item_serial_entry', args=[item.pk])
        self.assertRedirects(expand_resp, serial_url)
        item.refresh_from_db()
        self.assertTrue(item.has_device_serials)
        self.assertIsNone(item.serial_number)
        self.assertEqual(item.device_serial_number, '')
        self.assertEqual(item.master_serial_number, 'MASTER-TJ-LOT')
        unit1 = item.device_serials.get(unit_index=1)
        self.assertEqual(unit1.device_serial_number, 'DEV-TJ-001')
        self.assertEqual(unit1.serial_number, 'SN-TJ-001')

        # Page 2 pre-populates unit #1 and saves units 2 & 3
        p2_get = self.client.get(serial_url).content.decode()
        self.assertIn('value="DEV-TJ-001"', p2_get)
        self.assertIn('value="SN-TJ-001"', p2_get)
        p2_save = self.client.post(serial_url, {
            'master_serial_number': 'MASTER-TJ-LOT',
            'device_serial_1': 'DEV-TJ-001',
            'device_serial_2': 'DEV-TJ-002',
            'device_serial_3': 'DEV-TJ-003',
            'serial_1': 'SN-TJ-001',
            'serial_2': 'SN-TJ-002',
            'serial_3': 'SN-TJ-003',
        })
        self.assertRedirects(p2_save, reverse('inventory:item_list'))
        self.assertEqual(
            list(item.device_serials.order_by('unit_index').values_list('device_serial_number', 'serial_number')),
            [
                ('DEV-TJ-001', 'SN-TJ-001'),
                ('DEV-TJ-002', 'SN-TJ-002'),
                ('DEV-TJ-003', 'SN-TJ-003'),
            ],
        )
