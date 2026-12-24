import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import ActivityLog
from departments.models import Department
from divisions.models import City, Division
from inventory.models import InventoryDeviceSerial, InventoryItem, ItemCategory, StockLedger
from inventory.services import (
    approve_inter_division_transfer,
    cancel_outgoing_issue,
    create_inter_division_transfer,
    create_inventory_item_with_stock,
    delete_inward_receipt,
    delete_outgoing_issue,
    dispatch_inter_division_transfer,
    inspect_inward_receipt,
    issue_outgoing_inventory,
    receive_inter_division_transfer,
    record_inward_receipt,
    record_return_and_faulty,
    save_device_serial_numbers,
    transition_return_repair_status,
)
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from railway_lines.models import RailwayLine, StorageLocation
from reports.models import GeneratedReport
from returns.models import ReturnedFaultyItem
from transfers.models import InterDivisionTransfer

User = get_user_model()


class LogicFixesAndUXTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._temp_media = tempfile.mkdtemp(prefix='rcil_ims_logic_test_')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._temp_media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self._media_override = override_settings(MEDIA_ROOT=self._temp_media)
        self._media_override.enable()
        self.addCleanup(self._media_override.disable)

        self.admin = User.objects.create_user(
            username='logic_admin',
            email='logic_admin@railways.gov.in',
            password='StrongPassword!123',
            role='ADMIN',
            is_staff=True,
            is_superuser=True,
        )
        self.city = City.objects.create(name='Bhopal', code='BPL', state='MP')
        self.div = Division.objects.create(
            division_name='Bhopal Territory',
            division_code='BPL-TER',
            railway_zone='WCR-BPL',
            city=self.city,
            location='Habibganj DRM',
            in_charge='A. Verma',
        )
        self.dept = Department.objects.create(
            department_name='MPLS Core NOC',
            department_code='NOC',
            division=self.div,
            in_charge='K. Singh',
        )
        self.line = RailwayLine.objects.create(
            line_name='BPL-Itarsi',
            line_code='BPL-ET',
            division=self.div,
            department=self.dept,
            station_location='Bhopal Jn',
        )
        self.store = StorageLocation.objects.create(
            name='BPL Central Store',
            code='BPL-S1',
            division=self.div,
            department=self.dept,
        )
        self.cat = ItemCategory.objects.create(name='MPLS Switches', code='MPLS-SW')

    def test_territory_create_and_edit_with_optional_section(self):
        self.client.force_login(self.admin)

        get_resp = self.client.get(reverse('divisions:division_create'))
        self.assertEqual(get_resp.status_code, 200)
        get_html = get_resp.content.decode()
        self.assertIn('Optional section or zone identifier', get_html)

        # Create Territory without railway_zone (Section)
        create_resp = self.client.post(reverse('divisions:division_create'), {
            'division_name': 'Kota Territory',
            'division_code': 'KOTA-TER',
            'railway_zone': '',
            'city': self.city.pk,
            'location': 'Kota DRM Office',
            'in_charge': 'R. Meena',
            'is_active': 'on',
        })
        self.assertRedirects(create_resp, reverse('divisions:division_list'))
        kota = Division.objects.get(division_code='KOTA-TER')
        self.assertEqual(kota.railway_zone, '')

        # Edit Territory leaving railway_zone blank
        edit_resp = self.client.post(reverse('divisions:division_edit', args=[kota.pk]), {
            'division_name': 'Kota Junction Territory',
            'division_code': 'KOTA-TER',
            'railway_zone': '',
            'city': self.city.pk,
            'location': 'Kota DRM Office Updated',
            'in_charge': 'R. Meena',
            'is_active': 'on',
        })
        self.assertRedirects(edit_resp, reverse('divisions:division_detail', args=[kota.pk]))
        kota.refresh_from_db()
        self.assertEqual(kota.division_name, 'Kota Junction Territory')
        self.assertEqual(kota.railway_zone, '')

        # List, Detail, City Detail, and Dependencies API render cleanly with no blank zone option
        list_resp = self.client.get(reverse('divisions:division_list'))
        self.assertEqual(list_resp.status_code, 200)
        self.assertNotIn('<option value=""></option>', list_resp.content.decode())
        self.assertEqual(self.client.get(reverse('divisions:division_detail', args=[kota.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('divisions:city_detail', args=[self.city.pk])).status_code, 200)

        dep_json = self.client.get(f"{reverse('divisions:dependencies_api')}?division_id={kota.pk}").json()
        self.assertEqual(dep_json['railway_zone'], '')

    def test_repaired_faulty_item_restores_to_available_inventory_immediately(self):
        self.client.force_login(self.admin)

        # Single-unit serialized asset
        router = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Core Edge Router',
                category=self.cat,
                item_type=InventoryItem.ItemType.SERIALIZED,
                serial_number='SN-EDGE-01',
                division=self.div,
                department=self.dept,
            ),
            initial_quantity=1,
            user=self.admin,
        )
        issue = issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=router,
                quantity_issued=1,
                recipient_name='V. Joshi',
                employee_id='EMP-501',
                division=self.div,
                department=self.dept,
                purpose_of_issue='Edge POP',
            ),
            user=self.admin,
        )
        ret = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=router,
                outgoing_issue=issue,
                returned_quantity=1,
                returned_by_name='V. Joshi',
                employee_id='EMP-501',
                division=self.div,
                department=self.dept,
                reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
                physical_condition=InventoryItem.Condition.FAULTY,
                fault_description='PSU failed',
            ),
            user=self.admin,
        )

        # Pending -> Confirmed Faulty -> Under Repair -> Repair Completed
        transition_return_repair_status(
            ret.pk,
            new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
            inspection_remarks='PSU dead',
            user=self.admin,
        )
        transition_return_repair_status(
            ret.pk,
            new_status=ReturnedFaultyItem.RepairStatus.UNDER_REPAIR,
            inspection_remarks='Replacing PSU',
            user=self.admin,
        )
        transition_return_repair_status(
            ret.pk,
            new_status=ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
            inspection_remarks='PSU replaced & tested',
            user=self.admin,
        )

        router.refresh_from_db()
        ret.refresh_from_db()
        self.assertEqual(router.available_quantity, 1)
        self.assertEqual(router.under_repair_quantity, 0)
        self.assertEqual(router.faulty_quantity, 0)
        self.assertEqual(router.inventory_status, InventoryItem.Status.AVAILABLE)
        self.assertEqual(router.inventory_condition, InventoryItem.Condition.GOOD)
        self.assertIsNotNone(ret.resolved_at)

        # Repair Completed should NOT appear in active faulty_only=1 queue
        faulty_queue_html = self.client.get(reverse('returns:return_list') + '?faulty_only=1').content.decode()
        self.assertNotIn(ret.transaction_id, faulty_queue_html)

        # Moving REPAIR_COMPLETED -> READY_FOR_REUSE must NOT double-count stock
        transition_return_repair_status(
            ret.pk,
            new_status=ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
            inspection_remarks='Final sign-off',
            user=self.admin,
        )
        router.refresh_from_db()
        self.assertEqual(router.available_quantity, 1)
        self.assertEqual(router.total_quantity, 1)
        latest_led = StockLedger.objects.filter(reference_id=ret.transaction_id).order_by('-id').first()
        self.assertEqual(latest_led.quantity_changed, 0)

        # Test reverting REPAIR_COMPLETED -> CONFIRMED_FAULTY and direct CONFIRMED_FAULTY -> REPAIR_COMPLETED
        cons = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Optical SFP Module',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div,
                department=self.dept,
            ),
            initial_quantity=10,
            user=self.admin,
        )
        ret2 = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=cons,
                returned_quantity=3,
                return_source=ReturnedFaultyItem.ReturnSource.FROM_STORE,
                returned_by_name='Store Audit',
                division=self.div,
                department=self.dept,
                reason_for_return=ReturnedFaultyItem.ReturnReason.NOT_WORKING,
                physical_condition=InventoryItem.Condition.FAULTY,
            ),
            user=self.admin,
        )
        transition_return_repair_status(
            ret2.pk,
            new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
            inspection_remarks='3 SFP faulty',
            user=self.admin,
        )
        transition_return_repair_status(
            ret2.pk,
            new_status=ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
            inspection_remarks='Direct bench repair completed',
            user=self.admin,
        )
        cons.refresh_from_db()
        self.assertEqual(cons.available_quantity, 10)
        self.assertEqual(cons.faulty_quantity, 0)

        # Revert REPAIR_COMPLETED -> CONFIRMED_FAULTY deducts from available back to faulty
        transition_return_repair_status(
            ret2.pk,
            new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
            inspection_remarks='Failed burn-in retest',
            user=self.admin,
        )
        cons.refresh_from_db()
        ret2.refresh_from_db()
        self.assertEqual(cons.available_quantity, 7)
        self.assertEqual(cons.faulty_quantity, 3)
        self.assertIsNone(ret2.resolved_at)

    def test_serialized_multi_unit_issue_serial_selection_addition_and_full_lifecycle(self):
        self.client.force_login(self.admin)

        batch_item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='ASR-920 Access Router',
                category=self.cat,
                item_type=InventoryItem.ItemType.SERIALIZED,
                division=self.div,
                department=self.dept,
            ),
            initial_quantity=3,
            user=self.admin,
        )
        save_device_serial_numbers(
            batch_item.pk,
            ['ASR-SN-01', 'ASR-SN-02', 'ASR-SN-03'],
            device_serial_numbers=['DEV-01', 'DEV-02', 'DEV-03'],
            user=self.admin,
        )

        # 1. Issuing multi-unit SERIALIZED without serials MUST fail (form + service)
        bad_post = self.client.post(reverse('outgoing:issue_create'), {
            'inventory_item': batch_item.pk,
            'serial_number': '',
            'quantity_issued': 2,
            'recipient_name': 'S. Nair',
            'employee_id': 'EMP-701',
            'division': self.div.pk,
            'department': self.dept.pk,
            'issue_date': str(timezone.localdate()),
            'purpose_of_issue': 'Ring deployment',
            'status': OutgoingIssue.Status.ISSUED,
        })
        self.assertEqual(bad_post.status_code, 200)
        self.assertIn('requires selecting or adding 2 unique serial number', bad_post.content.decode())
        self.assertEqual(OutgoingIssue.objects.filter(inventory_item=batch_item).count(), 0)

        with self.assertRaises(ValidationError):
            issue_outgoing_inventory(
                OutgoingIssue(
                    inventory_item=batch_item,
                    quantity_issued=1,
                    recipient_name='S. Nair',
                    employee_id='EMP-701',
                    division=self.div,
                    department=self.dept,
                    purpose_of_issue='No serial',
                ),
                user=self.admin,
            )

        # 2. Selecting 2 registered serials via checkboxes succeeds & marks them ISSUED
        ds1 = batch_item.device_serials.get(serial_number='ASR-SN-01')
        ds2 = batch_item.device_serials.get(serial_number='ASR-SN-02')
        ok_post = self.client.post(reverse('outgoing:issue_create'), {
            'inventory_item': batch_item.pk,
            'selected_device_serial_ids': [ds1.pk, ds2.pk],
            'quantity_issued': 2,
            'recipient_name': 'S. Nair',
            'employee_id': 'EMP-701',
            'division': self.div.pk,
            'department': self.dept.pk,
            'issue_date': str(timezone.localdate()),
            'purpose_of_issue': 'Ring deployment',
            'status': OutgoingIssue.Status.ISSUED,
        })
        issue1 = OutgoingIssue.objects.get(inventory_item=batch_item)
        self.assertRedirects(ok_post, reverse('outgoing:issue_detail', args=[issue1.pk]))
        self.assertEqual(issue1.serial_number, 'ASR-SN-01, ASR-SN-02')

        ds1.refresh_from_db()
        ds2.refresh_from_db()
        self.assertEqual(ds1.status, InventoryDeviceSerial.UnitStatus.ISSUED)
        self.assertEqual(ds1.assigned_issue_id, issue1.pk)
        self.assertEqual(ds2.status, InventoryDeviceSerial.UnitStatus.ISSUED)

        # 3. Trying to issue ASR-SN-01 again is blocked
        with self.assertRaises(ValidationError):
            issue_outgoing_inventory(
                OutgoingIssue(
                    inventory_item=batch_item,
                    quantity_issued=1,
                    recipient_name='Other Tech',
                    employee_id='EMP-702',
                    division=self.div,
                    department=self.dept,
                    purpose_of_issue='Dup serial test',
                ),
                user=self.admin,
                selected_device_serial_ids=[ds1.pk],
            )

        # 4. Return ASR-SN-01 as faulty -> Repair Completed -> ds1 returns to AVAILABLE and can be re-issued!
        ret = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=batch_item,
                outgoing_issue=issue1,
                returned_quantity=1,
                returned_by_name='S. Nair',
                employee_id='EMP-701',
                division=self.div,
                department=self.dept,
                reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
                physical_condition=InventoryItem.Condition.FAULTY,
            ),
            user=self.admin,
            selected_device_serial_ids=[ds1.pk],
        )
        ds1.refresh_from_db()
        self.assertEqual(ds1.status, InventoryDeviceSerial.UnitStatus.RETURNED_INSPECTION)
        self.assertEqual(ds1.active_return_id, ret.pk)

        transition_return_repair_status(
            ret.pk,
            new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
            inspection_remarks='Fan fault',
            user=self.admin,
        )
        ds1.refresh_from_db()
        self.assertEqual(ds1.status, InventoryDeviceSerial.UnitStatus.FAULTY)

        transition_return_repair_status(
            ret.pk,
            new_status=ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
            inspection_remarks='Fan replaced',
            user=self.admin,
        )
        ds1.refresh_from_db()
        batch_item.refresh_from_db()
        self.assertEqual(ds1.status, InventoryDeviceSerial.UnitStatus.AVAILABLE)
        self.assertIsNone(ds1.active_return_id)
        self.assertEqual(batch_item.available_quantity, 2)  # ASR-SN-01 + ASR-SN-03

        # 5. Add new serial inline on Issue when issuing unentered unit (e.g. after quantity expansion via item_edit)
        self.client.post(reverse('inventory:item_edit', args=[batch_item.pk]), {
            'item_name': batch_item.item_name,
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.SERIALIZED,
            'master_serial_number': batch_item.master_serial_number,
            'unit_of_measurement': batch_item.unit_of_measurement,
            'quantity': 4,
            'minimum_stock_level': 0,
            'division': self.div.pk,
            'department': self.dept.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
        })
        inline_post = self.client.post(reverse('outgoing:issue_create'), {
            'inventory_item': batch_item.pk,
            'new_serial_numbers': ['ASR-SN-04'],
            'quantity_issued': 1,
            'recipient_name': 'P. Das',
            'employee_id': 'EMP-703',
            'division': self.div.pk,
            'department': self.dept.pk,
            'issue_date': str(timezone.localdate()),
            'purpose_of_issue': 'Inline serial add',
            'status': OutgoingIssue.Status.ISSUED,
        })
        issue2 = OutgoingIssue.objects.get(employee_id='EMP-703')
        self.assertRedirects(inline_post, reverse('outgoing:issue_detail', args=[issue2.pk]))
        ds4 = batch_item.device_serials.get(serial_number='ASR-SN-04')
        self.assertEqual(ds4.status, InventoryDeviceSerial.UnitStatus.ISSUED)
        self.assertEqual(ds4.assigned_issue_id, issue2.pk)

        # 6. Cancelling issue2 releases ASR-SN-04 back to AVAILABLE
        cancel_outgoing_issue(issue2.pk, user=self.admin, reason='Not needed')
        ds4.refresh_from_db()
        self.assertEqual(ds4.status, InventoryDeviceSerial.UnitStatus.AVAILABLE)
        self.assertIsNone(ds4.assigned_issue_id)

        # 7. Deleting an active issue releases its assigned serials back to AVAILABLE
        issue3 = issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=batch_item,
                quantity_issued=1,
                recipient_name='Temp',
                employee_id='EMP-704',
                division=self.div,
                department=self.dept,
                purpose_of_issue='Delete release test',
            ),
            user=self.admin,
            selected_device_serial_ids=[ds4.pk],
        )
        ds4.refresh_from_db()
        self.assertEqual(ds4.status, InventoryDeviceSerial.UnitStatus.ISSUED)
        delete_outgoing_issue(issue3.pk, user=self.admin)
        ds4.refresh_from_db()
        self.assertEqual(ds4.status, InventoryDeviceSerial.UnitStatus.AVAILABLE)

    def test_consumable_does_not_force_bulk_serials_and_zero_initial_pct_fix(self):
        self.client.force_login(self.admin)

        # Creating Consumable with qty=20 should redirect directly to item_detail (NOT item_serial_entry)
        resp = self.client.post(reverse('inventory:item_create'), {
            'item_name': '24F OFC Patch Cord',
            'category': self.cat.pk,
            'item_type': InventoryItem.ItemType.CONSUMABLE,
            'unit_of_measurement': 'Nos',
            'initial_quantity': 20,
            'minimum_stock_level': 5,
            'division': self.div.pk,
            'department': self.dept.pk,
            'inventory_condition': InventoryItem.Condition.NEW,
        })
        item = InventoryItem.objects.get(item_name='24F OFC Patch Cord')
        self.assertRedirects(resp, reverse('inventory:item_detail', args=[item.pk]))
        self.assertFalse(item.has_device_serials)

        # Optional serial numbers can still be added when issuing consumable stock
        out_resp = self.client.post(reverse('outgoing:issue_create'), {
            'inventory_item': item.pk,
            'new_serial_numbers': ['PATCH-01', 'PATCH-02'],
            'quantity_issued': 2,
            'recipient_name': 'Tech X',
            'employee_id': 'EMP-801',
            'division': self.div.pk,
            'department': self.dept.pk,
            'issue_date': str(timezone.localdate()),
            'purpose_of_issue': 'Rack patch',
            'status': OutgoingIssue.Status.ISSUED,
        })
        issue = OutgoingIssue.objects.get(inventory_item=item)
        self.assertRedirects(out_resp, reverse('outgoing:issue_detail', args=[issue.pk]))
        self.assertEqual(issue.serial_number, 'PATCH-01, PATCH-02')

        # Item starting at initial_quantity=0 then receiving 10 units via Inward should show 100% Green
        zero_start = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Zero Start Cable',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div,
                department=self.dept,
            ),
            initial_quantity=0,
            user=self.admin,
        )
        inw_zero = record_inward_receipt(
            InwardReceipt(
                inventory_item=zero_start,
                inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
                quantity_received=10,
                received_from='Vendor',
                receiving_division=self.div,
                department=self.dept,
                receiving_location='BPL Store',
                reason_for_receiving='Initial delivery',
                inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            ),
            user=self.admin,
        )
        inspect_inward_receipt(
            inw_zero.pk,
            inspection_status=InwardReceipt.InspectionStatus.APPROVED,
            remarks='Approved delivery',
            user=self.admin,
        )
        zero_start.refresh_from_db()
        self.assertEqual(zero_start.stock_availability_pct, 100)
        self.assertEqual(zero_start.stock_availability_color, 'green')

    def test_inventory_ux_list_detail_and_return_stepper_render_cleanly(self):
        self.client.force_login(self.admin)

        item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='UX Test Switch',
                category=self.cat,
                item_type=InventoryItem.ItemType.SERIALIZED,
                division=self.div,
                department=self.dept,
            ),
            initial_quantity=2,
            user=self.admin,
        )
        save_device_serial_numbers(item.pk, ['UX-SN-1', 'UX-SN-2'], user=self.admin)

        list_html = self.client.get(reverse('inventory:item_list')).content.decode()
        self.assertIn('Quick View:', list_html)
        self.assertIn('faulty_repair=1', list_html)
        self.assertIn('stock-progress-bar', list_html)
        self.assertIn('More Filters', list_html)

        faulty_list_resp = self.client.get(reverse('inventory:item_list') + '?faulty_repair=1')
        self.assertEqual(faulty_list_resp.status_code, 200)

        detail_html = self.client.get(reverse('inventory:item_detail', args=[item.pk])).content.decode()
        self.assertIn('Unit Status', detail_html)
        self.assertIn('UX-SN-1', detail_html)
        self.assertIn('Manage Serials', detail_html)

        info_json = self.client.get(f"{reverse('inventory:item_info_api')}?item_id={item.pk}").json()
        self.assertEqual(len(info_json['available_device_serials']), 2)

        ret = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=item,
                returned_quantity=1,
                return_source=ReturnedFaultyItem.ReturnSource.FROM_STORE,
                returned_by_name='Store Check',
                division=self.div,
                department=self.dept,
                reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
                physical_condition=InventoryItem.Condition.FAULTY,
            ),
            user=self.admin,
            selected_device_serial_ids=[item.device_serials.first().pk],
        )
        ret_html = self.client.get(reverse('returns:return_detail', args=[ret.pk])).content.decode()
        self.assertIn('repair-stepper', ret_html)
        self.assertIn('repairImpactPreview', ret_html)

    def test_railway_line_removed_fields_and_compact_textarea_ux(self):
        self.client.force_login(self.admin)
        create_html = self.client.get(reverse('railway_lines:line_create')).content.decode()
        for removed in ('start_station', 'end_station', 'track_length_km'):
            self.assertNotIn(removed, create_html)
        self.assertNotIn('rows="10"', create_html)
        self.assertIn('rows="2"', create_html)

        resp = self.client.post(reverse('railway_lines:line_create'), {
            'division': self.div.pk,
            'department': self.dept.pk,
            'line_name': 'Delhi - Jaipur Link',
            'line_code': 'DEL-JP-01',
            'station_location': 'Rewari Jn',
            'inventory_purpose': 'Core OFC Ring',
            'remarks': 'Compact form check',
            'is_active': 'on',
        })
        self.assertEqual(resp.status_code, 302)
        created_line = RailwayLine.objects.get(line_code='DEL-JP-01')

        edit_html = self.client.get(reverse('railway_lines:line_edit', args=[created_line.pk])).content.decode()
        for removed in ('start_station', 'end_station', 'track_length_km'):
            self.assertNotIn(removed, edit_html)

        div_html = self.client.get(reverse('divisions:division_create')).content.decode()
        self.assertNotIn('rows="10"', div_html)
        self.assertIn('rows="2"', div_html)

        from django import forms
        from accounts.forms import BootstrapFormMixin

        class SampleForm(BootstrapFormMixin, forms.Form):
            notes = forms.CharField(widget=forms.Textarea)

        self.assertEqual(SampleForm().fields['notes'].widget.attrs['rows'], 3)

    def test_return_create_item_prefill_and_register_quick_views(self):
        self.client.force_login(self.admin)
        item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Quick Prefill Module',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div,
                department=self.dept,
                station_location='Lucknow Charbagh',
            ),
            initial_quantity=5,
            user=self.admin,
        )
        prefill_html = self.client.get(reverse('returns:return_create') + f'?item={item.pk}').content.decode()
        self.assertRegex(prefill_html, rf'<option value="{item.pk}"[^>]*selected')

        for url in [
            reverse('outgoing:issue_list'),
            reverse('outgoing:issue_list') + '?pending=1',
            reverse('inward:receipt_list'),
            reverse('inward:receipt_list') + '?status=PENDING_INSPECTION',
            reverse('returns:return_list'),
            reverse('returns:return_list') + '?faulty_only=1',
            reverse('transfers:transfer_list'),
            reverse('transfers:transfer_list') + '?status=IN_TRANSIT',
        ]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200)
            self.assertIn('Quick View:', res.content.decode())

    def test_attractive_login_theme_and_day_night_mode_controls(self):
        from pathlib import Path

        anon = self.client_class()
        login_resp = anon.get(reverse('accounts:login'))
        self.assertEqual(login_resp.status_code, 200)
        login_html = login_resp.content.decode()
        self.assertIn('login-brand-logo', login_html)
        self.assertIn('height="44"', login_html)
        self.assertIn('railway.css?v=20261216_fix1', login_html)
        self.assertIn('noc-horizon-fill', login_html)
        self.assertIn('pageshow', login_html)
        self.assertIn('login-card-banner', login_html)
        self.assertNotIn('login-showcase-panel', login_html)
        self.assertIn('data-theme-toggle', login_html)
        self.assertIn('mpls_ims_theme', login_html)
        self.assertIn('login-noc-footer', login_html)
        self.assertIn('login-card-footer', login_html)

        self.client.force_login(self.admin)
        dash_resp = self.client.get(reverse('dashboard:index'))
        self.assertEqual(dash_resp.status_code, 200)
        dash_html = dash_resp.content.decode()
        self.assertIn('data-theme-toggle', dash_html)
        self.assertIn('id="themeToggleBtn"', dash_html)
        self.assertIn('mpls_ims_theme', dash_html)
        self.assertIn('rail-theme-change', dash_html)
        self.assertIn('railway.js?v=20261210c_fix1', dash_html)
        self.assertIn('rail-dev-watermark', dash_html)
        self.assertIn('Developer : Nitesh Mhatre', dash_html)

        css_text = Path('static/css/railway.css').read_text(encoding='utf-8')
        self.assertIn('[data-bs-theme="dark"]', css_text)
        self.assertIn('.rail-theme-toggle', css_text)
        self.assertIn('.rail-dev-watermark', css_text)
        self.assertIn('.login-card-banner', css_text)
        self.assertIn('.login-card-footer', css_text)
        self.assertIn('.login-noc-footer', css_text)
        self.assertIn('.login-brand-logo', css_text)
        self.assertIn('height: 44px;', css_text)

    def test_low_stock_default_50_pct_disable_and_custom_triggers(self):
        from accounts.models import SystemSetting

        self.client.force_login(self.admin)
        cfg = SystemSetting.get_solo()
        self.assertTrue(cfg.enable_percentage_low_stock)
        self.assertEqual(cfg.low_stock_percentage_threshold, 50)

        # 1. Default 50% auto trigger
        item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='50 Pct Trigger Fiber Cord',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div,
                department=self.dept,
                minimum_stock_level=2,
            ),
            initial_quantity=20,
            user=self.admin,
        )
        self.assertEqual(item.low_stock_trigger_mode, InventoryItem.LowStockTriggerMode.DEFAULT_PERCENT)
        self.assertFalse(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.AVAILABLE)

        # Issue 9 -> 11/20 = 55% (> 50%) -> still AVAILABLE
        issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=item,
                quantity_issued=9,
                recipient_name='Field Tech A',
                employee_id='EMP-50A',
                division=self.div,
                department=self.dept,
                issue_date=timezone.localdate(),
                purpose_of_issue='Test 55%',
                status=OutgoingIssue.Status.ISSUED,
            ),
            user=self.admin,
        )
        item.refresh_from_db()
        self.assertEqual(item.available_quantity, 11)
        self.assertFalse(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.AVAILABLE)
        self.assertFalse(InventoryItem.low_stock_queryset().filter(pk=item.pk).exists())

        # Issue 1 more -> 10/20 = 50% (<= 50%) -> LOW_STOCK!
        issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=item,
                quantity_issued=1,
                recipient_name='Field Tech B',
                employee_id='EMP-50B',
                division=self.div,
                department=self.dept,
                issue_date=timezone.localdate(),
                purpose_of_issue='Test 50%',
                status=OutgoingIssue.Status.ISSUED,
            ),
            user=self.admin,
        )
        item.refresh_from_db()
        self.assertEqual(item.available_quantity, 10)
        self.assertTrue(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.LOW_STOCK)
        self.assertTrue(InventoryItem.low_stock_queryset().filter(pk=item.pk).exists())

        # Verify Inventory ?low_stock=1 and Dashboard show it
        low_list_html = self.client.get(reverse('inventory:item_list') + '?low_stock=1').content.decode()
        self.assertIn('50 Pct Trigger Fiber Cord', low_list_html)

        # 2. Per-item DISABLED -> clears low stock even at 50%
        item.low_stock_trigger_mode = InventoryItem.LowStockTriggerMode.DISABLED
        item.save()
        item.refresh_from_db()
        self.assertFalse(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.AVAILABLE)
        self.assertFalse(InventoryItem.low_stock_queryset().filter(pk=item.pk).exists())

        # 3. Per-item CUSTOM_QTY -> set custom threshold 10 (triggers), then 3 (does not trigger)
        item.low_stock_trigger_mode = InventoryItem.LowStockTriggerMode.CUSTOM_QTY
        item.minimum_stock_level = 3
        item.save()
        item.refresh_from_db()
        self.assertFalse(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.AVAILABLE)
        item.minimum_stock_level = 10
        item.save()
        item.refresh_from_db()
        self.assertTrue(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.LOW_STOCK)
        self.assertTrue(InventoryItem.low_stock_queryset().filter(pk=item.pk).exists())

        # 4. Per-item CUSTOM_PERCENT -> 25% (50% > 25% -> AVAILABLE), 60% (50% <= 60% -> LOW_STOCK)
        item.low_stock_trigger_mode = InventoryItem.LowStockTriggerMode.CUSTOM_PERCENT
        item.low_stock_threshold_pct = 25
        item.save()
        item.refresh_from_db()
        self.assertFalse(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.AVAILABLE)
        item.low_stock_threshold_pct = 60
        item.save()
        item.refresh_from_db()
        self.assertTrue(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.LOW_STOCK)
        self.assertTrue(InventoryItem.low_stock_queryset().filter(pk=item.pk).exists())

        # 5. Global System Settings disable & custom default percentage via HTTP POST
        item.low_stock_trigger_mode = InventoryItem.LowStockTriggerMode.DEFAULT_PERCENT
        item.save()
        self.assertEqual(item.inventory_status, InventoryItem.Status.LOW_STOCK)

        settings_post_disable = self.client.post(reverse('accounts:settings'), {
            'organization_name': cfg.organization_name,
            'default_railway_zone': cfg.default_railway_zone,
            'low_stock_percentage_threshold': 50,
            'default_minimum_stock_level': cfg.default_minimum_stock_level,
            'items_per_page': cfg.items_per_page,
            'enable_overdue_alerts': 'on',
            'allow_viewer_shared_reports': 'on',
            'support_contact_email': cfg.support_contact_email,
            'system_notice': cfg.system_notice,
        })
        self.assertEqual(settings_post_disable.status_code, 302)
        item.refresh_from_db()
        self.assertFalse(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.AVAILABLE)
        self.assertFalse(InventoryItem.low_stock_queryset().filter(pk=item.pk).exists())

        # Re-enable with custom global threshold 40% (item at 50% stays AVAILABLE), then 55% (becomes LOW_STOCK)
        self.client.post(reverse('accounts:settings'), {
            'organization_name': cfg.organization_name,
            'default_railway_zone': cfg.default_railway_zone,
            'enable_percentage_low_stock': 'on',
            'low_stock_percentage_threshold': 40,
            'default_minimum_stock_level': cfg.default_minimum_stock_level,
            'items_per_page': cfg.items_per_page,
            'enable_overdue_alerts': 'on',
            'allow_viewer_shared_reports': 'on',
            'support_contact_email': cfg.support_contact_email,
            'system_notice': cfg.system_notice,
        })
        item.refresh_from_db()
        self.assertFalse(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.AVAILABLE)

        self.client.post(reverse('accounts:settings'), {
            'organization_name': cfg.organization_name,
            'default_railway_zone': cfg.default_railway_zone,
            'enable_percentage_low_stock': 'on',
            'low_stock_percentage_threshold': 55,
            'default_minimum_stock_level': cfg.default_minimum_stock_level,
            'items_per_page': cfg.items_per_page,
            'enable_overdue_alerts': 'on',
            'allow_viewer_shared_reports': 'on',
            'support_contact_email': cfg.support_contact_email,
            'system_notice': cfg.system_notice,
        })
        item.refresh_from_db()
        self.assertTrue(item.is_low_stock)
        self.assertEqual(item.inventory_status, InventoryItem.Status.LOW_STOCK)
        self.assertTrue(InventoryItem.low_stock_queryset().filter(pk=item.pk).exists())

    def test_security_transfer_serials_inward_serials_excel_and_sync_fixes(self):
        import io
        import openpyxl
        from django.core.files.uploadedfile import SimpleUploadedFile
        from accounts.models import SystemSetting
        from inventory.services import (
            approve_inter_division_transfer,
            create_inter_division_transfer,
            dispatch_inter_division_transfer,
            receive_inter_division_transfer,
            reject_or_cancel_transfer,
        )
        from inventory.utils import validate_document_file
        from transfers.models import InterDivisionTransfer

        self.client.force_login(self.admin)

        # 1. Magic-byte upload validation rejects HTML spoofed as PDF or fake JPG
        fake_pdf = SimpleUploadedFile('evil.pdf', b'<html><script>alert(1)</script></html>', content_type='application/pdf')
        with self.assertRaises(ValidationError):
            validate_document_file(fake_pdf, label='PO')
        fake_jpg = SimpleUploadedFile('bad.jpg', b'NOTAJPEG', content_type='image/jpeg')
        with self.assertRaises(ValidationError):
            validate_document_file(fake_jpg, label='Challan')
        valid_pdf = SimpleUploadedFile('good.pdf', b'%PDF-1.4\n%%EOF\n', content_type='application/pdf')
        self.assertEqual(validate_document_file(valid_pdf, label='PO'), valid_pdf)

        # 2. Protected media includes X-Content-Type-Options: nosniff
        media_dir = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=media_dir):
                item = create_inventory_item_with_stock(
                    InventoryItem(
                        item_name='Transfer Serial Router',
                        category=self.cat,
                        item_type=InventoryItem.ItemType.SERIALIZED,
                        division=self.div,
                        department=self.dept,
                        purchase_order_document=SimpleUploadedFile('po.pdf', b'%PDF-1.4\n%%EOF\n', content_type='application/pdf'),
                    ),
                    initial_quantity=3,
                    user=self.admin,
                )
                save_device_serial_numbers(item.pk, ['TR-SN-01', 'TR-SN-02', 'TR-SN-03'], user=self.admin)

                dl = self.client.get(item.purchase_order_document.url)
                self.assertEqual(dl.status_code, 200)
                self.assertEqual(dl.headers.get('X-Content-Type-Options'), 'nosniff')
                if hasattr(dl, 'streaming_content'):
                    _ = b''.join(dl.streaming_content)
                for cl in getattr(dl, '_resource_closers', []):
                    cl()

                # 3. Excel export includes per-unit device serial numbers
                xlsx_resp = self.client.get(reverse('imports_exports:export_excel', args=['inventory_master']))
                wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content), read_only=True)
                all_cells = ' '.join(
                    str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True) for v in row if v
                )
                self.assertIn('TR-SN-02', all_cells)

                # 4. Outgoing issue edit disables serial_number changes on serialized items
                ds1 = item.device_serials.get(serial_number='TR-SN-01')
                issue = issue_outgoing_inventory(
                    OutgoingIssue(
                        inventory_item=item,
                        quantity_issued=1,
                        recipient_name='Tech One',
                        employee_id='EMP-901',
                        division=self.div,
                        department=self.dept,
                        purpose_of_issue='Deployment',
                    ),
                    user=self.admin,
                    selected_device_serial_ids=[ds1.pk],
                )
                self.client.post(reverse('outgoing:issue_edit', args=[issue.pk]), {
                    'serial_number': 'TAMPERED-SN',
                    'recipient_name': 'Tech One Edited',
                    'employee_id': 'EMP-901',
                    'division': self.div.pk,
                    'department': self.dept.pk,
                    'issue_date': str(timezone.localdate()),
                    'purpose_of_issue': 'Deployment',
                    'status': issue.status,
                })
                issue.refresh_from_db()
                self.assertEqual(issue.recipient_name, 'Tech One Edited')
                self.assertEqual(issue.serial_number, 'TR-SN-01')

                # 5. Returns (both FROM_STORE and FROM_ISSUED) reject missing serial selection
                with self.assertRaises(ValidationError):
                    record_return_and_faulty(
                        ReturnedFaultyItem(
                            inventory_item=item,
                            return_source=ReturnedFaultyItem.ReturnSource.FROM_STORE,
                            returned_quantity=1,
                            returned_by_name='Store Keeper',
                            division=self.div,
                            department=self.dept,
                            reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
                            physical_condition=InventoryItem.Condition.FAULTY,
                        ),
                        user=self.admin,
                    )

                # 6. Multi-serial transfer requires serials, moves serial on receive, and reverts on cancel
                other_div = Division.objects.create(division_name='East Dest', division_code='ER-DEST', location='Kolkata')
                other_dept = Department.objects.create(division=other_div, department_name='NOC', department_code='NOC')

                with self.assertRaises(ValidationError):
                    create_inter_division_transfer(
                        InterDivisionTransfer(
                            inventory_item=item,
                            quantity_transferred=1,
                            sending_division=self.div,
                            sending_department=self.dept,
                            sending_location='Store A',
                            receiving_division=other_div,
                            receiving_department=other_dept,
                            receiving_location='Store B',
                            transfer_reason='No serial test',
                        ),
                        user=self.admin,
                    )

                ds2 = item.device_serials.get(serial_number='TR-SN-02')
                ds3 = item.device_serials.get(serial_number='TR-SN-03')

                trf_cancel = create_inter_division_transfer(
                    InterDivisionTransfer(
                        inventory_item=item,
                        quantity_transferred=1,
                        sending_division=self.div,
                        sending_department=self.dept,
                        sending_location='Store A',
                        receiving_division=other_div,
                        receiving_department=other_dept,
                        receiving_location='Store B',
                        transfer_reason='Cancel revert test',
                    ),
                    user=self.admin,
                    selected_device_serial_ids=[ds2.pk],
                )
                approve_inter_division_transfer(trf_cancel.pk, user=self.admin)
                dispatch_inter_division_transfer(trf_cancel.pk, user=self.admin)
                ds2.refresh_from_db()
                self.assertEqual(ds2.status, InventoryDeviceSerial.UnitStatus.IN_TRANSIT)
                reject_or_cancel_transfer(trf_cancel.pk, new_status=InterDivisionTransfer.Status.CANCELLED, user=self.admin)
                ds2.refresh_from_db()
                self.assertEqual(ds2.status, InventoryDeviceSerial.UnitStatus.AVAILABLE)
                self.assertIsNone(ds2.active_transfer_id)

                trf_ok = create_inter_division_transfer(
                    InterDivisionTransfer(
                        inventory_item=item,
                        quantity_transferred=1,
                        sending_division=self.div,
                        sending_department=self.dept,
                        sending_location='Store A',
                        receiving_division=other_div,
                        receiving_department=other_dept,
                        receiving_location='Store B',
                        transfer_reason='Full serial move',
                    ),
                    user=self.admin,
                    selected_device_serial_ids=[ds3.pk],
                )
                approve_inter_division_transfer(trf_ok.pk, user=self.admin)
                dispatch_inter_division_transfer(trf_ok.pk, user=self.admin)
                receive_inter_division_transfer(trf_ok.pk, user=self.admin)
                trf_ok.refresh_from_db()
                ds3.refresh_from_db()
                dest_item = trf_ok.destination_inventory_item
                self.assertIsNotNone(dest_item)
                self.assertEqual(ds3.inventory_item_id, dest_item.pk)
                self.assertEqual(ds3.status, InventoryDeviceSerial.UnitStatus.AVAILABLE)
                self.assertIsNone(ds3.active_transfer_id)

                # 7. Multi-serial Inward receipt requires Inspection Gate & captures inline serials
                inw_res = self.client.post(reverse('inward:receipt_create'), {
                    'inventory_item': item.pk,
                    'inward_type': InwardReceipt.InwardType.NEW_PURCHASE,
                    'quantity_received': 1,
                    'inspection_status': InwardReceipt.InspectionStatus.PENDING_INSPECTION,
                    'received_from': 'Vendor',
                    'receiving_division': self.div.pk,
                    'department': self.dept.pk,
                    'receiving_location': 'Store A',
                    'received_date': str(timezone.localdate()),
                    'reason_for_receiving': 'Spare replenishment',
                    'item_condition': InventoryItem.Condition.NEW,
                })
                self.assertEqual(inw_res.status_code, 302)
                created_inw = InwardReceipt.objects.filter(inventory_item=item).order_by('-id').first()
                insp_res = self.client.post(reverse('inward:receipt_inspect', args=[created_inw.pk]), {
                    'inspection_status': InwardReceipt.InspectionStatus.APPROVED,
                    'accepted_quantity': 1,
                    'remarks': 'QC verified',
                    'new_serial_numbers': 'TR-SN-04',
                })
                self.assertEqual(insp_res.status_code, 302)
                self.assertTrue(item.device_serials.filter(serial_number='TR-SN-04').exists())

                # 8. SystemSetting.save() auto-syncs stored LOW_STOCK, and 0-available excluded from low_stock_queryset
                cons = create_inventory_item_with_stock(
                    InventoryItem(
                        item_name='Sync & Zero Check Consumable',
                        category=self.cat,
                        item_type=InventoryItem.ItemType.CONSUMABLE,
                        division=self.div,
                        department=self.dept,
                    ),
                    initial_quantity=10,
                    user=self.admin,
                )
                issue_outgoing_inventory(
                    OutgoingIssue(
                        inventory_item=cons,
                        quantity_issued=6,
                        recipient_name='Tech Two',
                        employee_id='EMP-902',
                        division=self.div,
                        department=self.dept,
                        purpose_of_issue='Drop to 40%',
                    ),
                    user=self.admin,
                )
                cons.refresh_from_db()
                self.assertEqual(cons.inventory_status, InventoryItem.Status.LOW_STOCK)

                cfg = SystemSetting.get_solo()
                cfg.enable_percentage_low_stock = False
                cfg.save()
                cons.refresh_from_db()
                self.assertEqual(cons.inventory_status, InventoryItem.Status.AVAILABLE)

                cfg.enable_percentage_low_stock = True
                cfg.save()
                cons.refresh_from_db()
                self.assertEqual(cons.inventory_status, InventoryItem.Status.LOW_STOCK)

                # Drain remaining 4 -> 0 available -> NOT in low_stock_queryset
                issue_outgoing_inventory(
                    OutgoingIssue(
                        inventory_item=cons,
                        quantity_issued=4,
                        recipient_name='Tech Three',
                        employee_id='EMP-903',
                        division=self.div,
                        department=self.dept,
                        purpose_of_issue='Drain to 0',
                    ),
                    user=self.admin,
                )
                cons.refresh_from_db()
                self.assertEqual(cons.available_quantity, 0)
                self.assertFalse(cons.is_low_stock)
                self.assertFalse(InventoryItem.low_stock_queryset().filter(pk=cons.pk).exists())
        finally:
            shutil.rmtree(media_dir, ignore_errors=True)

    def test_dashboard_kpi_drilldown_counts_and_territory_low_stock_consistency(self):
        from django.core.cache import cache
        from accounts.models import SystemSetting
        from divisions.models import Division
        from divisions.views import _annotate_division_metrics
        from inventory.models import InventoryItem
        from inventory.services import (
            create_inventory_item_with_stock,
            inspect_inward_receipt,
            issue_outgoing_inventory,
            record_inward_receipt,
            record_return_and_faulty,
            transition_return_repair_status,
        )
        from inward.models import InwardReceipt
        from outgoing.models import OutgoingIssue
        from returns.models import ReturnedFaultyItem

        self.client.force_login(self.admin)

        drill = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Drilldown Router Card',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div,
                department=self.dept,
                minimum_stock_level=2,
            ),
            initial_quantity=20,
            user=self.admin,
        )
        out_tx = issue_outgoing_inventory(
            OutgoingIssue(
                inventory_item=drill,
                quantity_issued=10,
                recipient_name='Field Tech',
                employee_id='EMP-701',
                division=self.div,
                department=self.dept,
                purpose_of_issue='Field testing',
            ),
            user=self.admin,
        )
        # Send 2 -> UNDER_REPAIR, 1 -> SENT_TO_VENDOR, 1 -> CONFIRMED_FAULTY (Under Repair = 3, Faulty = 1)
        ret_rep = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=drill,
                outgoing_issue=out_tx,
                returned_quantity=2,
                return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
                returned_by_name='Field Tech',
                employee_id='EMP-701',
                division=self.div,
                department=self.dept,
                reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
            ),
            user=self.admin,
        )
        transition_return_repair_status(
            ret_rep.pk,
            new_status=ReturnedFaultyItem.RepairStatus.UNDER_REPAIR,
            inspection_remarks='Bench',
            user=self.admin,
        )

        ret_vendor = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=drill,
                outgoing_issue=out_tx,
                returned_quantity=1,
                return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
                returned_by_name='Field Tech',
                employee_id='EMP-701',
                division=self.div,
                department=self.dept,
                reason_for_return=ReturnedFaultyItem.ReturnReason.NOT_WORKING,
            ),
            user=self.admin,
        )
        transition_return_repair_status(
            ret_vendor.pk,
            new_status=ReturnedFaultyItem.RepairStatus.SENT_TO_VENDOR,
            inspection_remarks='OEM depot',
            user=self.admin,
        )

        ret_faulty = record_return_and_faulty(
            ReturnedFaultyItem(
                inventory_item=drill,
                outgoing_issue=out_tx,
                returned_quantity=1,
                return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
                returned_by_name='Field Tech',
                employee_id='EMP-701',
                division=self.div,
                department=self.dept,
                reason_for_return=ReturnedFaultyItem.ReturnReason.PHYSICALLY_DAMAGED,
            ),
            user=self.admin,
        )
        transition_return_repair_status(
            ret_faulty.pk,
            new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
            inspection_remarks='Damaged port',
            user=self.admin,
        )

        inw_item = create_inventory_item_with_stock(
            InventoryItem(
                item_name='Inward Test Switch',
                category=self.cat,
                item_type=InventoryItem.ItemType.CONSUMABLE,
                division=self.div,
                department=self.dept,
                minimum_stock_level=1,
            ),
            initial_quantity=2,
            user=self.admin,
        )
        rec_pending = record_inward_receipt(
            InwardReceipt(
                inventory_item=inw_item,
                item_category=self.cat,
                inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
                quantity_received=5,
                received_from='OEM Store',
                receiving_division=self.div,
                department=self.dept,
                receiving_location='Lucknow Store',
                reason_for_receiving='Spares batch',
                inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            ),
            user=self.admin,
        )
        inspect_inward_receipt(
            rec_pending.pk,
            inspection_status=InwardReceipt.InspectionStatus.APPROVED,
            remarks='OK',
            user=self.admin,
        )
        rec_rej = record_inward_receipt(
            InwardReceipt(
                inventory_item=inw_item,
                item_category=self.cat,
                inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
                quantity_received=3,
                received_from='OEM Store',
                receiving_division=self.div,
                department=self.dept,
                receiving_location='Lucknow Store',
                reason_for_receiving='Damaged batch',
                inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            ),
            user=self.admin,
        )
        inspect_inward_receipt(
            rec_rej.pk,
            inspection_status=InwardReceipt.InspectionStatus.REJECTED,
            remarks='Rejected on arrival',
            user=self.admin,
        )

        dash_resp = self.client.get(reverse('dashboard:index'))
        self.assertEqual(dash_resp.status_code, 200)
        kpis = dash_resp.context['kpis']
        dash_html = dash_resp.content.decode()
        self.assertEqual(kpis['under_repair_inventory'], 3)
        self.assertEqual(kpis['faulty_inventory'], 1)
        self.assertEqual(kpis['available_inventory'], 17)
        self.assertEqual(kpis['issued_inventory'], 6)
        self.assertEqual(kpis['received_inventory'], 5)
        self.assertEqual(kpis['low_stock_items'], 1)

        self.assertIn('?bucket=UNDER_REPAIR', dash_html)
        self.assertIn('?bucket=FAULTY', dash_html)
        self.assertIn('?has_available=1', dash_html)
        self.assertIn('?accepted_only=1', dash_html)
        self.assertNotIn('Avail / Min', dash_html)
        self.assertIn('Default Auto &lt;= 50%', dash_html)

        # Under Repair drill-down returns BOTH UNDER_REPAIR + SENT_TO_VENDOR totaling 3
        ur_resp = self.client.get(reverse('returns:return_list') + '?bucket=UNDER_REPAIR')
        self.assertEqual(ur_resp.status_code, 200)
        self.assertEqual(ur_resp.context['totals']['total_records'], 2)
        self.assertEqual(ur_resp.context['totals']['total_qty'], 3)

        # Isolated Faulty drill-down returns only CONFIRMED_FAULTY totaling 1
        flt_resp = self.client.get(reverse('returns:return_list') + '?bucket=FAULTY')
        self.assertEqual(flt_resp.status_code, 200)
        self.assertEqual(flt_resp.context['totals']['total_records'], 1)
        self.assertEqual(flt_resp.context['totals']['total_qty'], 1)

        # Legacy faulty_only=1 remains intact for full active queue
        fq_resp = self.client.get(reverse('returns:return_list') + '?faulty_only=1')
        self.assertEqual(fq_resp.context['totals']['total_qty'], 4)

        # Inventory has_available / has_issued & accurate Low Stock trigger label
        av_resp = self.client.get(reverse('inventory:item_list') + '?has_available=1')
        self.assertEqual(av_resp.context['totals']['avail_qty'], 17)
        self.assertNotIn('Below Min (2)', av_resp.content.decode())
        self.assertIn('Default Auto &lt;= 50%', av_resp.content.decode())

        iss_resp = self.client.get(reverse('inventory:item_list') + '?has_issued=1')
        self.assertEqual(iss_resp.context['totals']['issued_qty'], 6)

        # Inward accepted_only matches Dashboard Received KPI
        inw_resp = self.client.get(reverse('inward:receipt_list') + '?accepted_only=1')
        self.assertEqual(inw_resp.context['totals']['total_records'], 1)
        self.assertEqual(inw_resp.context['totals']['total_accepted'], 5)

        # Territory low_stock_count matches exact low_stock_queryset (1, not 0)
        ann = _annotate_division_metrics(Division.objects.filter(pk=self.div.pk)).get()
        self.assertEqual(ann.low_stock_count, 1)

        # SystemSetting.save() invalidates dashboard_kpis_payload_v1 immediately
        cache.set('dashboard_kpis_payload_v1', ({'stale': True}, {}), 60)
        cfg = SystemSetting.get_solo()
        cfg.organization_name = 'Updated NOC IMS'
        cfg.save()
        self.assertIsNone(cache.get('dashboard_kpis_payload_v1'))

    def test_audit_fixes_workflow_serials_immutability_reports_and_ui(self):
        """Regression tests for WF-01, WF-02, SER-01, SER-02, SER-03, AUD-01, RPT-01, and UI fixes."""
        self.client.force_login(self.admin)

        # 1. WF-01: Inward create form & service block immediate self-approval
        bad_inw_form = self.client.post(reverse('inward:receipt_create'), {
            'inventory_item': create_inventory_item_with_stock(
                InventoryItem(
                    item_name='WF01 Consumable',
                    category=self.cat,
                    item_type=InventoryItem.ItemType.CONSUMABLE,
                    division=self.div,
                    department=self.dept,
                ),
                initial_quantity=5,
                user=self.admin,
            ).pk,
            'inward_type': InwardReceipt.InwardType.NEW_PURCHASE,
            'quantity_received': 2,
            'inspection_status': InwardReceipt.InspectionStatus.APPROVED,
            'received_from': 'Bypass Vendor',
            'receiving_division': self.div.pk,
            'department': self.dept.pk,
            'receiving_location': 'BPL Central Store',
            'received_date': str(timezone.localdate()),
            'reason_for_receiving': 'Should be blocked on create',
            'item_condition': InventoryItem.Condition.NEW,
        })
        self.assertEqual(bad_inw_form.status_code, 200)
        self.assertFalse(InwardReceipt.objects.filter(received_from='Bypass Vendor').exists())

        # 2. SER-01 & SER-02: Multi-unit serialized inward requires serials on inspect, and delete cleans them up
        multi = create_inventory_item_with_stock(
            InventoryItem(
                item_name='SER Audit Router',
                category=self.cat,
                item_type=InventoryItem.ItemType.SERIALIZED,
                master_serial_number='MASTER-SER-AUD',
                division=self.div,
                department=self.dept,
            ),
            initial_quantity=3,
            user=self.admin,
        )
        save_device_serial_numbers(multi.pk, ['SER-A1', 'SER-A2', 'SER-A3'], user=self.admin)

        inw_multi = record_inward_receipt(
            InwardReceipt(
                inventory_item=multi,
                inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
                quantity_received=1,
                received_from='Nokia Plant',
                receiving_division=self.div,
                department=self.dept,
                receiving_location='BPL Central Store',
                reason_for_receiving='Extra unit',
                inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            ),
            user=self.admin,
        )
        # Missing serial numbers on inspection must fail (SER-01)
        with self.assertRaises(ValidationError):
            inspect_inward_receipt(
                inw_multi.pk,
                inspection_status=InwardReceipt.InspectionStatus.APPROVED,
                user=self.admin,
            )
        # Providing exact serial succeeds and links source_inward_receipt
        inspect_inward_receipt(
            inw_multi.pk,
            inspection_status=InwardReceipt.InspectionStatus.APPROVED,
            new_serial_numbers=['SER-A4'],
            user=self.admin,
        )
        ser_a4 = multi.device_serials.get(serial_number='SER-A4')
        self.assertEqual(ser_a4.source_inward_receipt_id, inw_multi.pk)

        # Deleting inward receipt reverses stock AND deletes unallocated SER-A4 (SER-02)
        delete_inward_receipt(inw_multi.pk, user=self.admin)
        multi.refresh_from_db()
        self.assertEqual(multi.total_quantity, 3)
        self.assertFalse(InventoryDeviceSerial.objects.filter(serial_number='SER-A4').exists())

        # 3. WF-02 & SER-03: Transfer requires approval before dispatch, and Serial Vault works after partial transfer-out
        other_div = Division.objects.create(division_name='Indore Territory', division_code='IDR-TER', location='Indore', in_charge='P. Rao')
        other_dept = Department.objects.create(division=other_div, department_name='NOC', department_code='NOC', in_charge='S. Jain')
        ds_move = multi.device_serials.get(serial_number='SER-A1')
        trf = create_inter_division_transfer(
            InterDivisionTransfer(
                inventory_item=multi,
                quantity_transferred=1,
                sending_division=self.div,
                sending_department=self.dept,
                sending_location='BPL Central Store',
                receiving_division=other_div,
                receiving_department=other_dept,
                receiving_location='Indore Store',
                transfer_reason='WF-02 & SER-03 check',
            ),
            user=self.admin,
            selected_device_serial_ids=[ds_move.pk],
        )
        # Dispatch before approval blocked (WF-02)
        with self.assertRaises(ValidationError):
            dispatch_inter_division_transfer(trf.pk, user=self.admin)
        trf_detail_pending = self.client.get(reverse('transfers:transfer_detail', args=[trf.pk])).content.decode()
        self.assertNotIn('Dispatch &amp; Move to In Transit', trf_detail_pending)

        approve_inter_division_transfer(trf.pk, user=self.admin)
        dispatch_inter_division_transfer(trf.pk, user=self.admin)
        receive_inter_division_transfer(trf.pk, user=self.admin)

        multi.refresh_from_db()
        self.assertEqual(multi.total_quantity, 2)
        self.assertEqual(multi.device_serials.count(), 2)
        # Serial Vault page now shows 2 units and saves cleanly (SER-03)
        serial_resp = self.client.post(reverse('inventory:item_serial_entry', args=[multi.pk]), {
            'master_serial_number': 'MASTER-SER-AUD',
            'serial_1': 'SER-A2',
            'serial_2': 'SER-A3-UPDATED',
            'device_serial_1': 'DEV-A2',
            'device_serial_2': 'DEV-A3',
        })
        self.assertRedirects(serial_resp, reverse('inventory:item_list'))
        self.assertTrue(multi.device_serials.filter(serial_number='SER-A3-UPDATED').exists())

        # 4. AUD-01: StockLedger and ActivityLog cannot be deleted
        ledger = multi.ledger_entries.first()
        act = ActivityLog.objects.first()
        self.assertEqual(self.client.post(reverse('inventory:ledger_delete', args=[ledger.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('audit:log_delete', args=[act.pk])).status_code, 403)
        self.assertTrue(StockLedger.objects.filter(pk=ledger.pk).exists())
        self.assertTrue(ActivityLog.objects.filter(pk=act.pk).exists())

        # 5. RPT-01: Saved report row_count auto-syncs on report_hub
        rpt = GeneratedReport.objects.create(
            report_type=GeneratedReport.ReportType.COMPLETE_INVENTORY,
            title='Live Sync Audit',
            filters_json={},
            row_count=0,
            is_shared_with_viewers=True,
            generated_by=self.admin,
        )
        hub_resp = self.client.get(reverse('reports:report_hub'))
        self.assertEqual(hub_resp.status_code, 200)
        rpt.refresh_from_db()
        self.assertEqual(rpt.row_count, InventoryItem.objects.count())

        # 6. UI markup checks (cache-buster, repair-stepper wrap, low-stock healthy green)
        dash_html = self.client.get(reverse('dashboard:index')).content.decode()
        self.assertIn('railway.css?v=20261216_fix1', dash_html)
        self.assertIn('railway.js?v=20261210c_fix1', dash_html)
        self.assertIn('All thresholds healthy', dash_html)
        self.assertIn('Operational NOC units', dash_html)
        self.assertIn('Sections &amp; Storage', dash_html)

        lines_html = self.client.get(reverse('railway_lines:line_list')).content.decode()
        self.assertIn('Sections &amp; Storage Locations', lines_html)
        self.assertIn('Lines / Sections', lines_html)
        self.assertIn('Storage Locations', lines_html)

        storage_html = self.client.get(reverse('railway_lines:storage_list')).content.decode()
        self.assertIn('Sections &amp; Storage Locations', storage_html)
        self.assertIn('Storage Locations', storage_html)
        self.assertIn('Manage territory depots, store rooms, rack/bin assignments, and stored inventory', storage_html)

        # 7. UI ergonomics & WAL status gate checks
        from accounts.backup_service import get_wal_archive_status
        from railway_lines.models import StorageLocation

        StorageLocation.objects.create(
            division=self.div,
            name='Delhi Test Vault',
            code='DEL-TST-01',
            station_name='New Delhi NOC',
        )
        dep_resp = self.client.get(reverse('divisions:dependencies_api'), {'division_id': self.div.pk})
        self.assertEqual(dep_resp.status_code, 200)
        dep_json = dep_resp.json()
        self.assertTrue(
            any(
                s.get('name') == 'Delhi Test Vault' and s.get('station_name') == 'New Delhi NOC'
                for s in dep_json['storage_locations']
            )
        )

        with self.settings(WAL_ARCHIVE_DIR=''):
            self.assertFalse(get_wal_archive_status()['configured'])

        backups_html = self.client.get(reverse('accounts:backup_dashboard')).content.decode()
        self.assertNotIn('PostgreSQL Engine &amp; WAL Point-in-Time Archiving:', backups_html)

        ret_create_html = self.client.get(reverse('returns:return_create')).content.decode()
        self.assertIn('col-md-2', ret_create_html)
        self.assertNotIn('col-md-1"', ret_create_html)

        trf_create_html = self.client.get(reverse('transfers:transfer_create')).content.decode()
        self.assertIn('id_receiving_storage_location', trf_create_html)
        self.assertIn('syncReceivingLocation', trf_create_html)

        item_create_html = self.client.get(reverse('inventory:item_create')).content.decode()
        self.assertIn('col-md-7 col-xl-4', item_create_html)
