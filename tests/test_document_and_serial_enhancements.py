import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import ActivityLog
from departments.models import Department
from divisions.models import City, Division
from inventory.models import InventoryDeviceSerial, InventoryItem, ItemCategory
from inventory.services import create_inventory_item_with_stock, delete_inventory_item, issue_outgoing_inventory
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from railway_lines.models import RailwayLine, StorageLocation
from returns.models import ReturnedFaultyItem
from transfers.models import InterDivisionTransfer

User = get_user_model()

VALID_PDF = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< >>\n%%EOF\n'
VALID_JPG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9'


class DocumentAndSerialWorkflowTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._temp_media = tempfile.mkdtemp(prefix='rcil_ims_test_media_')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._temp_media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self._media_override = override_settings(MEDIA_ROOT=self._temp_media)
        self._media_override.enable()
        self.addCleanup(self._media_override.disable)

        self.admin = User.objects.create_user(
            username='doc_admin',
            email='doc_admin@railways.gov.in',
            password='StrongPassword!123',
            role='ADMIN',
            is_staff=True,
            is_superuser=True,
        )
        self.viewer = User.objects.create_user(
            username='doc_viewer',
            email='doc_viewer@railways.gov.in',
            password='StrongPassword!123',
            role='VIEWER',
        )

        self.city_a = City.objects.create(name='Jaipur', code='JP', state='Rajasthan')
        self.city_b = City.objects.create(name='Ajmer', code='AII', state='Rajasthan')
        self.div_a = Division.objects.create(
            division_name='Jaipur Territory',
            division_code='JP-TER',
            railway_zone='NWR-SEC1',
            city=self.city_a,
        )
        self.div_b = Division.objects.create(
            division_name='Ajmer Territory',
            division_code='AII-TER',
            railway_zone='NWR-SEC2',
            city=self.city_b,
        )
        self.dept_a = Department.objects.create(
            department_name='Telecom NOC',
            department_code='TEL',
            division=self.div_a,
        )
        self.dept_b = Department.objects.create(
            department_name='S&T Field',
            department_code='ST',
            division=self.div_b,
        )
        self.line_a = RailwayLine.objects.create(
            line_name='JP-Rewari',
            line_code='JP-RE',
            division=self.div_a,
        )
        self.store_a = StorageLocation.objects.create(
            name='Jaipur Core Store',
            code='JP-STR',
            division=self.div_a,
            department=self.dept_a,
        )
        self.cat = ItemCategory.objects.create(name='MPLS Switches', code='MPLS-SW')

        self.single_item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Master Single Router',
                category=self.cat,
                item_type=InventoryItem.ItemType.SERIALIZED,
                serial_number='SN-MASTER-001',
                division=self.div_a,
                department=self.dept_a,
                railway_line=self.line_a,
                storage_location=self.store_a,
            ),
            initial_quantity=1,
            user=self.admin,
        )

    def test_add_inventory_form_labels_po_vendor_and_single_qty_workflow(self):
        self.client.force_login(self.admin)
        get_resp = self.client.get(reverse('inventory:item_create'))
        self.assertEqual(get_resp.status_code, 200)
        html = get_resp.content.decode()
        self.assertIn('Territory', html)
        self.assertIn('Section', html)
        self.assertIn('Purchase Order (PO)', html)
        self.assertIn('Vendor Name', html)
        self.assertIn('enctype="multipart/form-data"', html)
        self.assertIn('id_purchase_date', html)
        self.assertIn('id_master_serial_number', html)

        # Invalid extension should fail validation
        bad_po = SimpleUploadedFile('po.exe', b'MZBAD', content_type='application/octet-stream')
        bad_resp = self.client.post(reverse('inventory:item_create'), {
            'item_name': 'Bad PO Switch',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': 'SN-BAD-PO-1',
            'unit_of_measurement': 'Nos',
            'initial_quantity': 1,
            'minimum_stock_level': 0,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
            'purchase_order_number': 'PO/ERR/01',
            'vendor_name': 'Bad Vendor',
            'purchase_order_document': bad_po,
        })
        self.assertEqual(bad_resp.status_code, 200)
        self.assertFalse(InventoryItem.objects.filter(item_name='Bad PO Switch').exists())

        # Valid single-unit submission redirects to item_detail
        good_po = SimpleUploadedFile('po_order_77.pdf', VALID_PDF, content_type='application/pdf')
        ok_resp = self.client.post(reverse('inventory:item_create'), {
            'item_name': 'Valid Single Optical Terminal',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': 'SN-OPT-77',
            'unit_of_measurement': 'Nos',
            'initial_quantity': 1,
            'minimum_stock_level': 0,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'railway_zone': 'North Section A',
            'inventory_condition': InventoryItem.Condition.NEW,
            'purchase_order_number': 'PO/RCIL/2026/077',
            'vendor_name': 'HFCL Telecom Ltd',
            'purchase_order_document': good_po,
            'remarks': 'Verified procurement lot',
        })
        created = InventoryItem.objects.get(item_name='Valid Single Optical Terminal')
        self.assertRedirects(ok_resp, reverse('inventory:item_detail', kwargs={'pk': created.pk}))
        self.assertEqual(created.initial_stock_quantity, 1)
        self.assertEqual(created.vendor_name, 'HFCL Telecom Ltd')
        self.assertEqual(created.purchase_order_number, 'PO/RCIL/2026/077')
        self.assertTrue(bool(created.purchase_order_document))

        detail_resp = self.client.get(reverse('inventory:item_detail', kwargs={'pk': created.pk}))
        self.assertEqual(detail_resp.status_code, 200)
        detail_html = detail_resp.content.decode()
        self.assertIn('HFCL Telecom Ltd', detail_html)
        self.assertIn('PO/RCIL/2026/077', detail_html)
        self.assertIn('North Section A', detail_html)
        self.assertIn('View Document', detail_html)

        media_resp = self.client.get(created.purchase_order_document.url)
        self.assertEqual(media_resp.status_code, 200)
        self.assertEqual(media_resp.headers.get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertEqual(b''.join(media_resp.streaming_content), VALID_PDF)
        for closer in getattr(media_resp, '_resource_closers', []):
            closer()
        media_resp._resource_closers.clear()

    def test_multi_quantity_serial_entry_workflow_and_validation(self):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('inventory:item_create'), {
            'item_name': 'Core Access Switch Batch',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'serial_number': '',
            'unit_of_measurement': 'Nos',
            'initial_quantity': 5,
            'minimum_stock_level': 1,
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
            'vendor_name': 'Cisco Partner',
            'purchase_order_number': 'PO/SW/500',
        })
        item = InventoryItem.objects.get(item_name='Core Access Switch Batch')
        self.assertTrue(item.has_device_serials)
        self.assertEqual(item.initial_stock_quantity, 5)
        self.assertEqual(item.available_quantity, 5)
        serial_url = reverse('inventory:item_serial_entry', kwargs={'pk': item.pk})
        self.assertRedirects(resp, serial_url)

        # GET renders exactly 5 input boxes
        entry_page = self.client.get(serial_url)
        self.assertEqual(entry_page.status_code, 200)
        entry_html = entry_page.content.decode()
        for i in range(1, 6):
            self.assertIn(f'Device Serial Number {i}', entry_html)

        # Incomplete submission rejected
        inc_resp = self.client.post(serial_url, {
            'serial_1': 'SW-01', 'serial_2': 'SW-02', 'serial_3': 'SW-03', 'serial_4': 'SW-04', 'serial_5': '',
        })
        self.assertEqual(inc_resp.status_code, 200)
        self.assertEqual(item.device_serials.count(), 0)

        # Intra-form case-insensitive duplicate rejected
        dup_resp = self.client.post(serial_url, {
            'serial_1': 'SW-01', 'serial_2': 'sw-01', 'serial_3': 'SW-03', 'serial_4': 'SW-04', 'serial_5': 'SW-05',
        })
        self.assertEqual(dup_resp.status_code, 200)
        self.assertEqual(item.device_serials.count(), 0)

        # Collision with existing InventoryItem.serial_number rejected
        coll_resp = self.client.post(serial_url, {
            'serial_1': 'sn-master-001', 'serial_2': 'SW-02', 'serial_3': 'SW-03', 'serial_4': 'SW-04', 'serial_5': 'SW-05',
        })
        self.assertEqual(coll_resp.status_code, 200)
        self.assertEqual(item.device_serials.count(), 0)

        # Valid 5 unique serials saves & redirects to Inventory List
        ok_resp = self.client.post(serial_url, {
            'serial_1': 'SW-LOT-101',
            'serial_2': 'SW-LOT-102',
            'serial_3': 'SW-LOT-103',
            'serial_4': 'SW-LOT-104',
            'serial_5': 'SW-LOT-105',
        })
        self.assertRedirects(ok_resp, reverse('inventory:item_list'))
        saved = list(item.device_serials.values_list('serial_number', flat=True))
        self.assertEqual(saved, ['SW-LOT-101', 'SW-LOT-102', 'SW-LOT-103', 'SW-LOT-104', 'SW-LOT-105'])

        # Detail view displays all 5 serials & item_list search finds via device serial
        detail_html = self.client.get(reverse('inventory:item_detail', kwargs={'pk': item.pk})).content.decode()
        self.assertIn('SW-LOT-103', detail_html)
        list_html = self.client.get(f"{reverse('inventory:item_list')}?q=SW-LOT-103").content.decode()
        self.assertIn(item.inventory_id, list_html)
        search_json = self.client.get(f"{reverse('inventory:item_search_api')}?q=SW-LOT-104").json()
        self.assertTrue(any(r['inventory_id'] == item.inventory_id for r in search_json['results']))

    def test_percentage_based_stock_status_and_auto_update(self):
        item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='SFP 10G Transceiver',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div_a,
                department=self.dept_a,
            ),
            initial_quantity=100,
            user=self.admin,
        )
        zero_item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Zero Stock Fixture',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div_a,
                department=self.dept_a,
            ),
            initial_quantity=0,
            user=self.admin,
        )
        self.assertEqual(zero_item.stock_availability_pct, 0)
        self.assertEqual(zero_item.stock_availability_color, 'red')

        # 85% -> Green
        issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=item,
                quantity_issued=15,
                recipient_name='Tech A',
                employee_id='E-1',
                division=self.div_a,
                department=self.dept_a,
                issue_date=timezone.localdate(),
                purpose_of_issue='Test Green',
            ),
            user=self.admin,
        )
        item.refresh_from_db()
        self.assertEqual(item.stock_availability_pct, 85)
        self.assertEqual(item.stock_availability_color, 'green')
        self.assertEqual(item.stock_availability_label, 'Green – 85%')

        # 50% -> Orange
        issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=item,
                quantity_issued=35,
                recipient_name='Tech B',
                employee_id='E-2',
                division=self.div_a,
                department=self.dept_a,
                issue_date=timezone.localdate(),
                purpose_of_issue='Test Orange',
            ),
            user=self.admin,
        )
        item.refresh_from_db()
        self.assertEqual(item.stock_availability_pct, 50)
        self.assertEqual(item.stock_availability_color, 'orange')

        # 15% -> Red
        issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=item,
                quantity_issued=35,
                recipient_name='Tech C',
                employee_id='E-3',
                division=self.div_a,
                department=self.dept_a,
                issue_date=timezone.localdate(),
                purpose_of_issue='Test Red',
            ),
            user=self.admin,
        )
        item.refresh_from_db()
        self.assertEqual(item.stock_availability_pct, 15)
        self.assertEqual(item.stock_availability_color, 'red')

        self.client.force_login(self.viewer)
        list_html = self.client.get(reverse('inventory:item_list')).content.decode()
        self.assertIn('Red', list_html)
        self.assertIn('15%', list_html)
        self.assertIn('stock-pct-red', list_html)

    def test_outgoing_inward_returns_transfers_document_uploads_and_views(self):
        item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='OFC Patch Bulk',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div_a,
                department=self.dept_a,
                railway_line=self.line_a,
                storage_location=self.store_a,
            ),
            initial_quantity=20,
            user=self.admin,
        )
        self.client.force_login(self.admin)

        # 1. Outgoing Delivery Challan (.jpg accepted, .txt rejected)
        self.assertIn('enctype="multipart/form-data"', self.client.get(reverse('outgoing:issue_create')).content.decode())
        bad_challan = SimpleUploadedFile('challan.txt', b'not allowed', content_type='text/plain')
        bad_out = self.client.post(reverse('outgoing:issue_create'), {
            'inventory_item': item.pk,
            'quantity_issued': 4,
            'recipient_name': 'Ramesh',
            'employee_id': 'EMP-44',
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'issue_date': str(timezone.localdate()),
            'purpose_of_issue': 'Field link',
            'status': OutgoingIssue.Status.ISSUED,
            'delivery_challan_document': bad_challan,
        })
        self.assertEqual(bad_out.status_code, 200)
        self.assertEqual(OutgoingIssue.objects.filter(inventory_item=item).count(), 0)

        challan_jpg = SimpleUploadedFile('challan_01.jpg', VALID_JPG, content_type='image/jpeg')
        ok_out = self.client.post(reverse('outgoing:issue_create'), {
            'inventory_item': item.pk,
            'quantity_issued': 4,
            'recipient_name': 'Ramesh',
            'employee_id': 'EMP-44',
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'issue_date': str(timezone.localdate()),
            'purpose_of_issue': 'Field link',
            'status': OutgoingIssue.Status.ISSUED,
            'delivery_challan_document': challan_jpg,
        })
        issue = OutgoingIssue.objects.get(inventory_item=item)
        self.assertRedirects(ok_out, reverse('outgoing:issue_detail', kwargs={'pk': issue.pk}))
        self.assertTrue(bool(issue.delivery_challan_document))

        # 2. Inward PO upload (.pdf)
        po_pdf = SimpleUploadedFile('inward_po.pdf', VALID_PDF, content_type='application/pdf')
        ok_inw = self.client.post(reverse('inward:receipt_create'), {
            'inventory_item': item.pk,
            'inward_type': InwardReceipt.InwardType.NEW_PURCHASE,
            'quantity_received': 5,
            'inspection_status': InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            'received_from': 'Vendor Depot',
            'receiving_division': self.div_a.pk,
            'department': self.dept_a.pk,
            'receiving_location': 'Jaipur Store',
            'received_date': str(timezone.localdate()),
            'reason_for_receiving': 'New batch',
            'item_condition': InventoryItem.Condition.NEW,
            'supporting_document': po_pdf,
        })
        receipt = InwardReceipt.objects.get(inventory_item=item)
        self.assertRedirects(ok_inw, reverse('inward:receipt_detail', kwargs={'pk': receipt.pk}))
        self.assertTrue(bool(receipt.supporting_document))

        # 3. Returned MRN upload (.jpeg)
        mrn_jpeg = SimpleUploadedFile('mrn_note.jpeg', VALID_JPG, content_type='image/jpeg')
        ok_ret = self.client.post(reverse('returns:return_create'), {
            'outgoing_issue': issue.pk,
            'inventory_item': item.pk,
            'return_source': ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            'returned_quantity': 2,
            'returned_by_name': 'Ramesh',
            'employee_id': 'EMP-44',
            'division': self.div_a.pk,
            'department': self.dept_a.pk,
            'return_date': str(timezone.localdate()),
            'reason_for_return': ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
            'physical_condition': InventoryItem.Condition.FAULTY,
            'fault_description': 'Port fault',
            'supporting_document': mrn_jpeg,
        })
        ret = ReturnedFaultyItem.objects.get(inventory_item=item)
        self.assertRedirects(ok_ret, reverse('returns:return_detail', kwargs={'pk': ret.pk}))
        self.assertTrue(bool(ret.supporting_document))

        # 4. Transfer STR upload (.pdf)
        self.assertIn('enctype="multipart/form-data"', self.client.get(reverse('transfers:transfer_create')).content.decode())
        str_pdf = SimpleUploadedFile('str_transfer.pdf', VALID_PDF, content_type='application/pdf')
        ok_trf = self.client.post(reverse('transfers:transfer_create'), {
            'inventory_item': item.pk,
            'quantity_transferred': 3,
            'sending_division': self.div_a.pk,
            'sending_department': self.dept_a.pk,
            'sending_location': 'Jaipur Core Store',
            'receiving_division': self.div_b.pk,
            'receiving_department': self.dept_b.pk,
            'receiving_location': 'Ajmer NOC',
            'transfer_date': str(timezone.localdate()),
            'transfer_reason': 'Load balance',
            'str_document': str_pdf,
        })
        trf = InterDivisionTransfer.objects.get(inventory_item=item)
        self.assertRedirects(ok_trf, reverse('transfers:transfer_detail', kwargs={'pk': trf.pk}))
        self.assertTrue(bool(trf.str_document))

        # Viewer can view every transaction detail & download each uploaded doc
        self.client.force_login(self.viewer)
        for url, doc_field, title in [
            (reverse('outgoing:issue_detail', kwargs={'pk': issue.pk}), issue.delivery_challan_document, 'Delivery Challan'),
            (reverse('inward:receipt_detail', kwargs={'pk': receipt.pk}), receipt.supporting_document, 'Purchase Order (PO)'),
            (reverse('returns:return_detail', kwargs={'pk': ret.pk}), ret.supporting_document, 'Material Return Note (MRN)'),
            (reverse('transfers:transfer_detail', kwargs={'pk': trf.pk}), trf.str_document, 'Stock Transfer Request (STR)'),
        ]:
            d_resp = self.client.get(url)
            self.assertEqual(d_resp.status_code, 200)
            self.assertIn(title, d_resp.content.decode())
            self.assertIn('View Document', d_resp.content.decode())
            dl_resp = self.client.get(doc_field.url)
            self.assertEqual(dl_resp.status_code, 200)
            _ = b''.join(dl_resp.streaming_content)
            for closer in getattr(dl_resp, '_resource_closers', []):
                closer()
            dl_resp._resource_closers.clear()

    def test_warranty_invoice_admin_only_permissions_and_missing_file_message(self):
        warranty_url = reverse('inventory:warranty_invoice_manage', kwargs={'pk': self.single_item.pk})
        detail_url = reverse('inventory:item_detail', kwargs={'pk': self.single_item.pk})

        # Normal/Viewer user is blocked (403) from uploading/deleting Warranty Invoice or accessing edit
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(warranty_url, {
            'action': 'upload',
            'warranty_invoice_document': SimpleUploadedFile('viewer.pdf', VALID_PDF, content_type='application/pdf'),
        }).status_code, 403)
        self.assertEqual(self.client.post(warranty_url, {'action': 'delete'}).status_code, 403)
        self.assertEqual(self.client.get(reverse('inventory:item_edit', kwargs={'pk': self.single_item.pk})).status_code, 403)

        viewer_html = self.client.get(detail_url).content.decode()
        self.assertIn('No Warranty Invoice has been uploaded', viewer_html)
        self.assertNotIn('Delete Warranty Invoice', viewer_html)
        self.assertNotIn('name="warranty_invoice_document"', viewer_html)

        # Admin uploads valid Warranty Invoice
        self.client.force_login(self.admin)
        up_resp = self.client.post(warranty_url, {
            'action': 'upload',
            'warranty_invoice_document': SimpleUploadedFile('warranty_2026.pdf', VALID_PDF, content_type='application/pdf'),
        })
        self.assertRedirects(up_resp, detail_url)
        self.single_item.refresh_from_db()
        self.assertTrue(bool(self.single_item.warranty_invoice_document))
        self.assertEqual(self.single_item.warranty_invoice_uploaded_by, self.admin)
        self.assertIsNotNone(self.single_item.warranty_invoice_uploaded_at)
        self.assertTrue(ActivityLog.objects.filter(module='Warranty Invoice', inventory_id=self.single_item.inventory_id).exists())

        # Admin Panel displays Warranty Invoice link
        admin_change = self.client.get(reverse('admin:inventory_inventoryitem_change', args=[self.single_item.pk]))
        self.assertEqual(admin_change.status_code, 200)
        self.assertIn('View Document', admin_change.content.decode())

        # Viewer can view the Warranty Invoice in view mode without edit/delete controls
        self.client.force_login(self.viewer)
        viewer_with_doc = self.client.get(detail_url).content.decode()
        self.assertIn('warranty_2026', viewer_with_doc)
        self.assertIn('View Document', viewer_with_doc)
        self.assertNotIn('Replace Warranty Invoice', viewer_with_doc)
        self.assertNotIn('Delete Warranty Invoice', viewer_with_doc)
        w_resp = self.client.get(self.single_item.warranty_invoice_document.url)
        self.assertEqual(w_resp.status_code, 200)
        self.assertEqual(b''.join(w_resp.streaming_content), VALID_PDF)
        for closer in getattr(w_resp, '_resource_closers', []):
            closer()
        w_resp._resource_closers.clear()

        # Simulate missing underlying file on disk -> friendly warning, no crash
        self.single_item.warranty_invoice_document.storage.delete(self.single_item.warranty_invoice_document.name)
        missing_html = self.client.get(detail_url).content.decode()
        self.assertIn('missing from media storage', missing_html)

        # Admin deletes Warranty Invoice reference cleanly
        self.client.force_login(self.admin)
        del_resp = self.client.post(warranty_url, {'action': 'delete'})
        self.assertRedirects(del_resp, detail_url)
        self.single_item.refresh_from_db()
        self.assertFalse(bool(self.single_item.warranty_invoice_document))

    def test_ux_ergonomics_dependencies_pagination_and_empty_states(self):
        self.client.force_login(self.admin)
        dep = self.client.get(f"{reverse('divisions:dependencies_api')}?division_id={self.div_a.pk}").json()
        self.assertEqual(dep.get('railway_zone'), 'NWR-SEC1')

        # 1-page inventory list displays summary record count
        list_html = self.client.get(reverse('inventory:item_list')).content.decode()
        self.assertIn('Showing <strong>1</strong> to <strong>1</strong> of <strong>1</strong> record', list_html)

        # Item detail displays Print and Clipboard Copy controls
        detail_html = self.client.get(reverse('inventory:item_detail', kwargs={'pk': self.single_item.pk})).content.decode()
        self.assertIn('window.print()', detail_html)
        self.assertIn('data-copy=', detail_html)

        # Global search short query guidance
        gs_html = self.client.get(f"{reverse('dashboard:global_search')}?q=a").content.decode()
        self.assertIn('2 characters', gs_html)

        # Empty dashboard shows Quick Start Setup guide
        delete_inventory_item(self.single_item.pk, user=self.admin)
        dash_html = self.client.get(reverse('dashboard:index')).content.decode()
        self.assertIn('Quick Start Setup', dash_html)

    def test_territory_rename_pagination_and_report_count_fix(self):
        self.client.force_login(self.admin)
        # Territory labels and single-page pagination counts visible
        div_html = self.client.get(reverse('divisions:division_list')).content.decode()
        self.assertIn('Territories &amp; Cities', div_html)
        self.assertIn('Showing <strong>1</strong> to <strong>2</strong> of <strong>2</strong>', div_html)

        dept_html = self.client.get(reverse('departments:department_list')).content.decode()
        self.assertIn('Showing <strong>1</strong> to <strong>2</strong> of <strong>2</strong>', dept_html)
        self.assertNotIn('>Division<', dept_html)

        line_html = self.client.get(reverse('railway_lines:line_list')).content.decode()
        self.assertIn('Showing <strong>1</strong> to <strong>1</strong> of <strong>1</strong>', line_html)

        trf_html = self.client.get(reverse('transfers:transfer_list')).content.decode()
        self.assertIn('Inter-Territory Inventory Transfers', trf_html)

        # Report view displays actual total_rows integer (previously rendered 0 due to |default:rows|length)
        rep_resp = self.client.get(reverse('reports:report_generate'), {
            'report_type': 'DIVISION_WISE',
            'action': 'view',
        })
        self.assertEqual(rep_resp.status_code, 200)
        rep_html = rep_resp.content.decode()
        self.assertIn('Total rows: <strong>2</strong>', rep_html)
        self.assertIn('Territory Name', rep_html)

    def test_improved_excel_feeder_csv_territory_po_and_serials(self):
        from imports_exports.models import ExcelImportLog
        self.client.force_login(self.admin)

        csv_body = (
            "item_name,category_code,item_type,quantity,territory_code,territory_name,section,"
            "department_code,department_name,purchase_order_number,vendor_name,device_serial_numbers,inventory_condition\n"
            "MPLS Core Chassis,NET,Serialized Asset,2,BKN-TER,Bikaner Territory,NWR-BKN,"
            "NOC,BKN NOC Ops,PO/BKN/2026/77,Juniper Partner India,SN-IMP-101;SN-IMP-102,NEW\n"
        ).encode('utf-8')
        upload = SimpleUploadedFile('inventory_feeder.csv', csv_body, content_type='text/csv')
        preview_resp = self.client.post(reverse('imports_exports:import_hub'), {
            'import_type': ExcelImportLog.ImportType.INVENTORY_MASTER,
            'duplicate_mode': ExcelImportLog.DuplicateMode.SKIP,
            'auto_create_missing': '1',
            'excel_file': upload,
        })
        batch = ExcelImportLog.objects.latest('id')
        preview_url = reverse('imports_exports:import_preview', args=[batch.batch_id])
        self.assertRedirects(preview_resp, preview_url)

        preview_html = self.client.get(preview_url).content.decode()
        self.assertIn('Confirm &amp; Process 1 Row(s)', preview_html)
        self.assertIn('Territories (1):', preview_html)
        self.assertNotIn('needs_new_item', preview_html)
        self.assertNotIn('target_inventory_id', preview_html)

        confirm_resp = self.client.post(reverse('imports_exports:import_confirm', args=[batch.batch_id]))
        self.assertRedirects(confirm_resp, preview_url)

        imported = InventoryItem.objects.get(item_name='MPLS Core Chassis')
        self.assertEqual(imported.division.division_code, 'BKN-TER')
        self.assertEqual(imported.division.railway_zone, 'NWR-BKN')
        self.assertEqual(imported.purchase_order_number, 'PO/BKN/2026/77')
        self.assertEqual(imported.vendor_name, 'Juniper Partner India')
        serials = list(
            InventoryDeviceSerial.objects.filter(inventory_item=imported).values_list('serial_number', flat=True)
        )
        self.assertEqual(serials, ['SN-IMP-101', 'SN-IMP-102'])

        # Validation rejects serial count mismatch cleanly
        bad_csv = (
            "item_name,category_code,item_type,quantity,territory_code,department_code,device_serial_numbers\n"
            "Bad Serial Router,NET,SERIALIZED,2,BKN-TER,NOC,ONLY-ONE-SERIAL\n"
        ).encode('utf-8')
        bad_upload = SimpleUploadedFile('bad_serials.csv', bad_csv, content_type='text/csv')
        self.client.post(reverse('imports_exports:import_hub'), {
            'import_type': ExcelImportLog.ImportType.INVENTORY_MASTER,
            'duplicate_mode': ExcelImportLog.DuplicateMode.SKIP,
            'excel_file': bad_upload,
        })
        bad_batch = ExcelImportLog.objects.latest('id')
        self.assertEqual(bad_batch.failed_rows, 1)
        self.assertFalse(InventoryItem.objects.filter(item_name='Bad Serial Router').exists())

    def test_attachment_viewer_id_report_prg_and_seed_command(self):
        from django.core.management import call_command

        self.assertFalse(hasattr(self.cat, 'device_serial_number'))
        self.client.force_login(self.admin)

        att_file = SimpleUploadedFile('spec_check.pdf', VALID_PDF, content_type='application/pdf')
        self.client.post(
            reverse('inventory:attachment_add', kwargs={'pk': self.single_item.pk}),
            {'attachments': att_file},
        )
        att = self.single_item.attachments.get()
        detail_html = self.client.get(reverse('inventory:item_detail', kwargs={'pk': self.single_item.pk})).content.decode()
        self.assertIn(f'data-bs-target="#att_{att.pk}"', detail_html)
        self.assertIn(f'id="att_{att.pk}"', detail_html)

        # Report hub Excel button has data-no-disable and POST action=view redirects via PRG preserving report_type & filters
        hub_html = self.client.get(reverse('reports:report_hub')).content.decode()
        self.assertIn('value="excel" class="btn btn-success btn-sm" data-no-disable', hub_html)

        prg_resp = self.client.post(reverse('reports:report_generate'), {
            'report_type': 'DIVISION_WISE',
            'division': str(self.div_a.pk),
            'action': 'view',
        })
        self.assertEqual(prg_resp.status_code, 302)
        self.assertIn('report_type=DIVISION_WISE', prg_resp.url)
        self.assertIn(f'division={self.div_a.pk}', prg_resp.url)

        follow_resp = self.client.get(prg_resp.url)
        self.assertEqual(follow_resp.status_code, 200)
        follow_html = follow_resp.content.decode()
        self.assertIn('Territory-Wise Inventory Report', follow_html)
        self.assertIn('value="excel" class="btn btn-success btn-sm" data-no-disable', follow_html)

        # seed_railway_data works cleanly alongside existing items (skips duplicates cleanly) and creates templates
        call_command('seed_railway_data')
        self.assertTrue(User.objects.filter(username='admin').exists())
        self.assertTrue(User.objects.filter(username='viewer').exists())

