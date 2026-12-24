from datetime import timedelta
from pathlib import Path
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import CustomUser, SystemSetting
from departments.models import Department
from divisions.models import City, Division
from imports_exports.models import ExcelImportLog
from imports_exports.services import build_template_bytes
from inventory.models import InventoryItem, ItemCategory
from inventory.services import (
    approve_inter_division_transfer,
    cancel_outgoing_issue,
    create_inter_division_transfer,
    create_inventory_item_with_stock,
    dispatch_inter_division_transfer,
    inspect_inward_receipt,
    issue_outgoing_inventory,
    receive_inter_division_transfer,
    record_inward_receipt,
    record_return_and_faulty,
    reject_or_cancel_transfer,
    save_device_serial_numbers,
    transition_return_repair_status,
)
from inward.models import InwardReceipt
from outgoing.models import OutgoingIssue
from railway_lines.models import RailwayLine, StorageLocation
from reports.models import GeneratedReport
from returns.models import ReturnedFaultyItem
from transfers.models import InterDivisionTransfer


def _sample_pdf(title: str) -> bytes:
    safe = ''.join(ch for ch in title if 32 <= ord(ch) < 127 and ch not in '()\\')[:60]
    stream = f'BT /F1 14 Tf 50 740 Td ({safe}) Tj ET'.encode('ascii')
    obj1 = b'1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n'
    obj2 = b'2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n'
    obj3 = (
        b'3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
        b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n'
    )
    obj4 = b'4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n'
    obj5 = f'5 0 obj\n<< /Length {len(stream)} >>\nstream\n'.encode('ascii') + stream + b'\nendstream\nendobj\n'
    header = b'%PDF-1.4\n'
    body = header + obj1 + obj2 + obj3 + obj4 + obj5
    return body + b'trailer\n<< /Root 1 0 R >>\n%%EOF\n'


SAMPLE_JPG = (
    b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00'
    b'\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c'
    b'\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c'
    b'\x1c $.\' ",#\x1c\x1c(7),01444\x1f\'9=82<.342\xff\xc0\x00\x0b\x08\x00'
    b'\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x1f\x00\x00\x01\x05\x01\x01'
    b'\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05'
    b'\x06\x07\x08\t\n\x0b\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xfb\xd4P\x00\xff\xd9'
)


class Command(BaseCommand):
    help = 'Seeds realistic railway & MPLS NOC cities, territories, departments, lines, inventory, serials, documents, workflows, users, and Excel templates.'

    @transaction.atomic
    def handle(self, *args, **options):
        SystemSetting.get_solo()

        admin_user, created_admin = CustomUser.objects.get_or_create(
            username='admin',
            defaults={
                'first_name': 'Arjun',
                'last_name': 'Verma',
                'email': 'admin@railtrack.gov.in',
                'role': CustomUser.Role.ADMIN,
                'employee_id': 'RLY-ADM-001',
                'designation': 'Chief Controller of Stores',
                'is_staff': True,
                'is_superuser': True,
            },
        )
        if created_admin:
            admin_user.set_password('RailAdmin@2026')
            admin_user.save()

        viewer_user, created_viewer = CustomUser.objects.get_or_create(
            username='viewer',
            defaults={
                'first_name': 'Meera',
                'last_name': 'Nair',
                'email': 'viewer@railtrack.gov.in',
                'role': CustomUser.Role.VIEWER,
                'employee_id': 'RLY-VW-001',
                'designation': 'Division Audit Officer',
            },
        )
        if created_viewer:
            viewer_user.set_password('RailViewer@2026')
            viewer_user.save()

        # Generate sample Excel templates in project folder `sample_templates/`
        tpl_dir = Path(settings.BASE_DIR) / 'sample_templates'
        tpl_dir.mkdir(exist_ok=True)
        for imp_type in ExcelImportLog.ImportType.values:
            (tpl_dir / f'{imp_type.lower()}_template.xlsx').write_bytes(build_template_bytes(imp_type))

        if InventoryItem.objects.exists():
            self.stdout.write(self.style.WARNING('Inventory data already exists; skipping duplicate seed.'))
            return

        # Cities
        city_del, _ = City.objects.get_or_create(name='New Delhi', defaults={'code': 'DEL', 'state': 'Delhi NCR', 'remarks': 'Northern NOC Core Hub'})
        city_bom, _ = City.objects.get_or_create(name='Mumbai', defaults={'code': 'BOM', 'state': 'Maharashtra', 'remarks': 'Western Trunk Hub'})
        city_maa, _ = City.objects.get_or_create(name='Chennai', defaults={'code': 'MAA', 'state': 'Tamil Nadu', 'remarks': 'Southern Regional Hub'})
        city_jp, _ = City.objects.get_or_create(name='Jaipur', defaults={'code': 'JP', 'state': 'Rajasthan', 'remarks': 'North Western NOC Hub'})
        city_lko, _ = City.objects.get_or_create(name='Lucknow', defaults={'code': 'LKO', 'state': 'Uttar Pradesh', 'remarks': 'Eastern Trunk Hub'})
        city_adi, _ = City.objects.get_or_create(name='Ahmedabad', defaults={'code': 'ADI', 'state': 'Gujarat', 'remarks': 'Western Freight & NOC Spur'})

        # Divisions / Territories
        div_del = Division.objects.create(
            division_name='Northern Delhi Territory',
            division_code='NR-DEL',
            railway_zone='Northern Railway',
            city=city_del,
            location='State Entry Road, New Delhi',
            in_charge='R.K. Malhotra',
            contact_email='drm.delhi@railways.gov.in',
            contact_number='011-23345600',
            remarks='Primary Northern Territory & MPLS Core Hub',
        )
        div_bct = Division.objects.create(
            division_name='Western Mumbai Central',
            division_code='WR-BCT',
            railway_zone='Western Railway',
            city=city_bom,
            location='Mumbai Central, Maharashtra',
            in_charge='S. Deshmukh',
            contact_email='drm.mumbai@railways.gov.in',
            contact_number='022-23078900',
            remarks='Western Suburban & trunk corridor stores',
        )
        div_mas = Division.objects.create(
            division_name='Southern Chennai Territory',
            division_code='SR-MAS',
            railway_zone='Southern Railway',
            city=city_maa,
            location='Park Town, Chennai',
            in_charge='K. Balasubramanian',
            contact_email='drm.chennai@railways.gov.in',
            contact_number='044-25354100',
        )
        div_jp = Division.objects.create(
            division_name='North Western Jaipur Territory',
            division_code='NWR-JP',
            railway_zone='North Western Railway',
            city=city_jp,
            location='Hasanpura Road, Jaipur',
            in_charge='A. Rathore',
            contact_email='drm.jaipur@railways.gov.in',
            contact_number='0141-2201400',
        )
        div_lko = Division.objects.create(
            division_name='Northern Lucknow Territory',
            division_code='NR-LKO',
            railway_zone='Northern Railway',
            city=city_lko,
            location='Hazratganj DRM Office, Lucknow',
            in_charge='P. Srivastava',
            contact_email='drm.lucknow@railways.gov.in',
            contact_number='0522-2200100',
        )
        div_adi = Division.objects.create(
            division_name='Western Ahmedabad Territory',
            division_code='WR-ADI',
            railway_zone='',
            city=city_adi,
            location='Kalupur DRM Complex, Ahmedabad',
            in_charge='M. Patel',
            contact_email='drm.ahmedabad@railways.gov.in',
            contact_number='079-22120100',
            remarks='Created without Section to validate optional Section workflow',
        )

        # Departments
        dept_del_st = Department.objects.create(
            division=div_del, department_name='Signal & Telecom', department_code='ST',
            in_charge='V.K. Saxena', contact_email='st.del@railways.gov.in', contact_number='9811001122',
            contact_details='Baroda House S&T Control Room',
        )
        dept_del_trk = Department.objects.create(
            division=div_del, department_name='Permanent Way / Track', department_code='TRK',
            in_charge='A.P. Singh', contact_email='trk.del@railways.gov.in', contact_number='9811003344',
        )
        dept_del_elc = Department.objects.create(
            division=div_del, department_name='Traction & Electrical', department_code='ELC',
            in_charge='N. Kulkarni', contact_email='elc.del@railways.gov.in', contact_number='9811005566',
        )
        dept_del_noc = Department.objects.create(
            division=div_del, department_name='MPLS Core NOC', department_code='NOC',
            in_charge='S. Bhatia', contact_email='noc.del@railways.gov.in', contact_number='9811007788',
            contact_details='24x7 National MPLS Operations Center',
        )
        dept_bct_st = Department.objects.create(
            division=div_bct, department_name='Signal & Telecom', department_code='ST',
            in_charge='P. Joshi', contact_email='st.bct@railways.gov.in', contact_number='9820001122',
        )
        dept_bct_trk = Department.objects.create(
            division=div_bct, department_name='Permanent Way / Track', department_code='TRK',
            in_charge='M. Patel', contact_email='trk.bct@railways.gov.in', contact_number='9820003344',
        )
        dept_mas_st = Department.objects.create(
            division=div_mas, department_name='Signal & Telecom', department_code='ST',
            in_charge='R. Sundar', contact_email='st.mas@railways.gov.in', contact_number='9840001122',
        )
        dept_jp_noc = Department.objects.create(
            division=div_jp, department_name='Optical & MPLS Telecom', department_code='NOC',
            in_charge='D. Shekhawat', contact_email='noc.jp@railways.gov.in', contact_number='9829001122',
        )
        dept_lko_ofc = Department.objects.create(
            division=div_lko, department_name='OFC & Transmission', department_code='OFC',
            in_charge='M. Tiwari', contact_email='ofc.lko@railways.gov.in', contact_number='9839001122',
        )

        # Additional sample operational users linked to territories/departments
        op1, created_op1 = CustomUser.objects.get_or_create(
            username='rajesh.noc',
            defaults={
                'first_name': 'Rajesh',
                'last_name': 'Kumar',
                'email': 'rajesh.k@railways.gov.in',
                'role': CustomUser.Role.VIEWER,
                'employee_id': 'EMP-NR-204',
                'designation': 'SSE (Signaling)',
                'phone_number': '9811223344',
                'division': div_del,
                'department': dept_del_st,
            },
        )
        if created_op1:
            op1.set_password('RailUser@2026')
            op1.save()

        op2, created_op2 = CustomUser.objects.get_or_create(
            username='ananya.admin',
            defaults={
                'first_name': 'Ananya',
                'last_name': 'Iyer',
                'email': 'ananya.iyer@railways.gov.in',
                'role': CustomUser.Role.ADMIN,
                'employee_id': 'EMP-LKO-112',
                'designation': 'Deputy Chief NOC Engineer',
                'phone_number': '9839005544',
                'division': div_lko,
                'department': dept_lko_ofc,
            },
        )
        if created_op2:
            op2.set_password('RailAdmin@2026')
            op2.save()

        # Railway Lines / Sections
        line_del_umb = RailwayLine.objects.create(
            division=div_del, department=dept_del_st, line_name='Delhi - Ambala Main Line',
            line_code='DEL-UMB', station_location='Panipat / Ambala Cantt',
            inventory_purpose='High-density passenger & freight mainline signaling & MPLS PoPs',
        )
        line_del_agc = RailwayLine.objects.create(
            division=div_del, department=dept_del_trk, line_name='Delhi - Agra Cantt Corridor',
            line_code='DEL-AGC', station_location='Mathura Jn',
            inventory_purpose='Semi-high speed track & interlocking maintenance',
        )
        line_bct_st = RailwayLine.objects.create(
            division=div_bct, department=dept_bct_st, line_name='Mumbai Central - Surat Line',
            line_code='BCT-ST', station_location='Valsad / Surat',
            inventory_purpose='Suburban & Western trunk corridor',
        )
        line_mas_bza = RailwayLine.objects.create(
            division=div_mas, department=dept_mas_st, line_name='Chennai - Gudur Section',
            line_code='MAS-GDR', station_location='Gummidipoondi',
            inventory_purpose='East coast signaling & traction corridor',
        )
        line_jp_re = RailwayLine.objects.create(
            division=div_jp, department=dept_jp_noc, line_name='Jaipur - Rewari Optical Ring',
            line_code='JP-RE', station_location='Alwar / Bandikui',
            inventory_purpose='Backbone 100G DWDM & MPLS ring connectivity',
        )
        line_lko_mb = RailwayLine.objects.create(
            division=div_lko, department=dept_lko_ofc, line_name='Lucknow - Moradabad Trunk',
            line_code='LKO-MB', station_location='Bareilly / Hardoi',
            inventory_purpose='Long-haul OFC & IP/MPLS network maintenance',
        )

        # Storage Locations
        str_del_01 = StorageLocation.objects.create(
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            name='Delhi Central S&T Depot', code='DEL-STR-01', station_name='New Delhi',
            rack_bin_info='Bay A / Rack 01-12', in_charge='H. Tiwari',
        )
        str_del_02 = StorageLocation.objects.create(
            division=div_del, department=dept_del_trk, railway_line=line_del_agc,
            name='Tughlakabad Track Yard', code='TKD-YARD-01', station_name='Tughlakabad',
            rack_bin_info='Open Yard B2', in_charge='D. Yadav',
        )
        str_del_noc = StorageLocation.objects.create(
            division=div_del, department=dept_del_noc, railway_line=line_del_umb,
            name='Delhi NOC Core Vault', code='DEL-NOC-01', station_name='New Delhi',
            rack_bin_info='ESD Rack MPLS-01..08', in_charge='S. Bhatia',
        )
        str_bct_01 = StorageLocation.objects.create(
            division=div_bct, department=dept_bct_st, railway_line=line_bct_st,
            name='Mahalaxmi General Stores', code='BCT-STR-01', station_name='Mahalaxmi',
            rack_bin_info='Rack C / Shelf 04', in_charge='K. Sawant',
        )
        str_jp_01 = StorageLocation.objects.create(
            division=div_jp, department=dept_jp_noc, railway_line=line_jp_re,
            name='Jaipur Telecom Depot', code='JP-STR-01', station_name='Jaipur Jn',
            rack_bin_info='Rack J-02 / Bin 05', in_charge='R. Meena',
        )
        str_lko_01 = StorageLocation.objects.create(
            division=div_lko, department=dept_lko_ofc, railway_line=line_lko_mb,
            name='Lucknow Central OFC Store', code='LKO-DEP-01', station_name='Lucknow Charbagh',
            rack_bin_info='Rack L-04 / Shelf 02', in_charge='J. Das',
        )

        # Categories
        cat_sig = ItemCategory.objects.create(name='Signaling Equipment', code='SIG', description='Point machines, relays, axle counters, LED signals')
        cat_mpls = ItemCategory.objects.create(name='MPLS & Core Routing', code='MPLS', description='Core routers, metro switches, line cards, chassis')
        cat_tel = ItemCategory.objects.create(name='Telecom & OFC', code='TEL', description='Optical fiber gear, SFPs, patch cords, VHF radios')
        cat_trk = ItemCategory.objects.create(name='Track Fittings & Fasteners', code='TRK', description='Elastic rail clips, fishplates, sleepers, switches')
        cat_elc = ItemCategory.objects.create(name='Traction & Power', code='ELC', description='OHE insulators, transformers, UPS batteries')
        cat_tst = ItemCategory.objects.create(name='Test & Measuring Gear', code='TST', description='OTDRs, optical power meters, protocol analyzers')

        today = timezone.localdate()

        # 1. Inventory Items (Consumables, Single Serialized, Multi-Unit Serialized Lots, Low-Stock, Documents & Attachments)
        item1 = InventoryItem(
            item_name='Digital Axle Counter Evaluation Card',
            item_description='Dual-channel fail-safe axle counter board for mainline block sections',
            category=cat_sig, item_type=InventoryItem.ItemType.CONSUMABLE,
            part_number='DAC-EV-400', manufacturer='Siemens Mobility', model_number='AZS-350',
            unit_of_measurement='Nos', minimum_stock_level=10,
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='New Delhi', storage_location=str_del_01,
            vendor_name='Siemens Mobility India Pvt Ltd',
            purchase_order_number='PO/NR/2026/0401',
            purchase_date=today - timedelta(days=90),
            warranty_expiry_date=today + timedelta(days=600),
            warranty_details='3 Years OEM Depot Replacement Warranty',
            purchase_order_document=SimpleUploadedFile('po_dac_ev400.pdf', _sample_pdf('PO/NR/2026/0401 - Siemens DAC Card'), content_type='application/pdf'),
            warranty_invoice_document=SimpleUploadedFile('warranty_dac_ev400.pdf', _sample_pdf('Warranty Invoice - Siemens DAC Card'), content_type='application/pdf'),
            inventory_condition=InventoryItem.Condition.NEW,
        )
        create_inventory_item_with_stock(
            item1,
            initial_quantity=40,
            user=admin_user,
            attachment_files=[SimpleUploadedFile('dac_datasheet.txt', b'Siemens AZS-350 Evaluation Board Technical Spec', content_type='text/plain')],
        )

        item2 = InventoryItem(
            item_name='Electric Point Machine IRS 220mm',
            item_description='High-thrust rotary locking electric point machine',
            category=cat_sig, item_type=InventoryItem.ItemType.SERIALIZED,
            part_number='PM-IRS-220', serial_number='SN-PM-2026-001', device_serial_number='DEV-PM-001',
            manufacturer='Alstom Rail', model_number='IRS-PM-V2',
            unit_of_measurement='Unit', minimum_stock_level=0,
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Panipat Jn', storage_location=str_del_01,
            vendor_name='Alstom Transport India',
            purchase_order_number='PO/NR/2026/0402',
            purchase_date=today - timedelta(days=120),
            warranty_expiry_date=today + timedelta(days=730),
            warranty_details='24 Months OEM Onsite Support',
        )
        create_inventory_item_with_stock(item2, initial_quantity=1, user=admin_user)

        item3 = InventoryItem(
            item_name='Electric Point Machine IRS 220mm',
            item_description='High-thrust rotary locking electric point machine',
            category=cat_sig, item_type=InventoryItem.ItemType.SERIALIZED,
            part_number='PM-IRS-220', serial_number='SN-PM-2026-002', device_serial_number='DEV-PM-002',
            manufacturer='Alstom Rail', model_number='IRS-PM-V2',
            unit_of_measurement='Unit', minimum_stock_level=0,
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Ambala Cantt', storage_location=str_del_01,
            vendor_name='Alstom Transport India',
            purchase_order_number='PO/NR/2026/0402',
            purchase_date=today - timedelta(days=120),
        )
        create_inventory_item_with_stock(item3, initial_quantity=1, user=admin_user)

        item4 = InventoryItem(
            item_name='Elastic Rail Clips (Pandrol Mark-V)',
            item_description='Spring steel elastic rail clip for 60kg rail sleepers',
            category=cat_trk, item_type=InventoryItem.ItemType.CONSUMABLE,
            part_number='ERC-MK5-60', manufacturer='Jindal Track', model_number='MK-V',
            unit_of_measurement='Nos', minimum_stock_level=100,
            division=div_del, department=dept_del_trk, railway_line=line_del_agc,
            station_location='Tughlakabad', storage_location=str_del_02,
            vendor_name='Jindal Track Systems',
            purchase_order_number='PO/NR/2026/0410',
            purchase_date=today - timedelta(days=60),
        )
        create_inventory_item_with_stock(item4, initial_quantity=85, user=admin_user)  # Intentional Low Stock!

        item5 = InventoryItem(
            item_name='VHF Locomotive Radio Transceiver',
            item_description='25W cab VHF transceiver for crew-control voice communication',
            category=cat_tel, item_type=InventoryItem.ItemType.SERIALIZED,
            part_number='VHF-LOC-25W', serial_number='SN-VHF-9081', device_serial_number='DEV-VHF-9081',
            manufacturer='Motorola Rail', model_number='MTR-25R',
            unit_of_measurement='Unit', minimum_stock_level=0,
            division=div_bct, department=dept_bct_st, railway_line=line_bct_st,
            station_location='Mumbai Central', storage_location=str_bct_01,
            vendor_name='Motorola Solutions India',
            purchase_order_number='PO/WR/2026/0118',
            purchase_date=today - timedelta(days=150),
        )
        create_inventory_item_with_stock(item5, initial_quantity=1, user=admin_user)

        item6 = InventoryItem(
            item_name='25kV OHE Composite Insulator',
            item_description='Silicone rubber composite cantilever insulator 25kV AC',
            category=cat_elc, item_type=InventoryItem.ItemType.CONSUMABLE,
            part_number='OHE-INS-25K', manufacturer='ABB Traction', model_number='COMP-25KV',
            unit_of_measurement='Nos', minimum_stock_level=15,
            division=div_del, department=dept_del_elc, railway_line=line_del_umb,
            station_location='New Delhi', storage_location=str_del_01,
            vendor_name='ABB Power Grids India',
            purchase_order_number='PO/NR/2026/0412',
            purchase_date=today - timedelta(days=45),
        )
        create_inventory_item_with_stock(item6, initial_quantity=50, user=admin_user)

        item7 = InventoryItem(
            item_name='LED Mainline 3-Aspect Signal Module',
            item_description='Weatherproof IP66 LED signal aspect unit (Red/Yellow/Green)',
            category=cat_sig, item_type=InventoryItem.ItemType.CONSUMABLE,
            part_number='SIG-LED-3A', manufacturer='Central Electronics', model_number='CEL-3A',
            unit_of_measurement='Nos', minimum_stock_level=8,
            division=div_mas, department=dept_mas_st, railway_line=line_mas_bza,
            station_location='Chennai Central',
            vendor_name='Central Electronics Ltd',
            purchase_order_number='PO/SR/2026/0119',
            purchase_date=today - timedelta(days=30),
        )
        create_inventory_item_with_stock(item7, initial_quantity=30, user=admin_user)

        # Multi-unit serialized lot #1 (Cisco ASR-9000 MPLS Router x 4) with Master Serial, Device Serials, PO/Warranty & Attachments
        item8 = InventoryItem(
            item_name='Cisco ASR-9000 MPLS Core Router',
            item_description='High-availability carrier-grade MPLS core router chassis with dual RSPs',
            category=cat_mpls, item_type=InventoryItem.ItemType.SERIALIZED,
            master_serial_number='MASTER-ASR9K-2026',
            part_number='ASR-9904-AC', manufacturer='Cisco Systems', model_number='ASR-9904',
            unit_of_measurement='Unit', minimum_stock_level=1,
            division=div_del, department=dept_del_noc, railway_line=line_del_umb,
            station_location='New Delhi NOC Core', storage_location=str_del_noc,
            vendor_name='Cisco Systems Partner India',
            purchase_order_number='PO/RCIL/NOC/2026/088',
            purchase_date=today - timedelta(days=55),
            warranty_expiry_date=today + timedelta(days=1095),
            warranty_details='3 Years Cisco SmartNet 24x7x4 NBD Hardware Replacement',
            purchase_order_document=SimpleUploadedFile('po_asr9k_batch.pdf', _sample_pdf('PO/RCIL/NOC/2026/088 - Cisco ASR-9000'), content_type='application/pdf'),
            warranty_invoice_document=SimpleUploadedFile('warranty_asr9k_batch.pdf', _sample_pdf('SmartNet Warranty Invoice - Cisco ASR-9000'), content_type='application/pdf'),
            inventory_condition=InventoryItem.Condition.NEW,
            remarks='Core MPLS aggregation node spares',
        )
        create_inventory_item_with_stock(
            item8,
            initial_quantity=4,
            user=admin_user,
            attachment_files=[
                SimpleUploadedFile('asr9k_rack_photo.jpg', SAMPLE_JPG, content_type='image/jpeg'),
                SimpleUploadedFile('asr9k_port_mapping.txt', b'Slot 0: 2x100GE, Slot 1: 20x10GE SFP+', content_type='text/plain'),
            ],
        )
        save_device_serial_numbers(
            item8.pk,
            ['SN-ASR-9001', 'SN-ASR-9002', 'SN-ASR-9003', 'SN-ASR-9004'],
            device_serial_numbers=['DEV-ASR-01', 'DEV-ASR-02', 'DEV-ASR-03', 'DEV-ASR-04'],
            master_serial_number='MASTER-ASR9K-2026',
            user=admin_user,
        )

        # Multi-unit serialized lot #2 (Juniper MX204 Metro Edge Switch x 3)
        item9 = InventoryItem(
            item_name='Juniper MX204 Metro Edge Switch',
            item_description='Compact 400G metro ethernet & MPLS PE router',
            category=cat_mpls, item_type=InventoryItem.ItemType.SERIALIZED,
            master_serial_number='MASTER-MX204-JP',
            part_number='MX204-HW-BASE', manufacturer='Juniper Networks', model_number='MX204',
            unit_of_measurement='Unit', minimum_stock_level=1,
            division=div_jp, department=dept_jp_noc, railway_line=line_jp_re,
            station_location='Jaipur NOC PoP', storage_location=str_jp_01,
            vendor_name='NetCom Solutions India',
            purchase_order_number='PO/NWR/2026/215',
            purchase_date=today - timedelta(days=40),
            warranty_expiry_date=today + timedelta(days=1000),
            warranty_details='3 Years Juniper Care Advance Replacement',
        )
        create_inventory_item_with_stock(item9, initial_quantity=3, user=admin_user)
        save_device_serial_numbers(
            item9.pk,
            ['SN-MX204-301', 'SN-MX204-302', 'SN-MX204-303'],
            device_serial_numbers=['DEV-MX-301', 'DEV-MX-302', 'DEV-MX-303'],
            master_serial_number='MASTER-MX204-JP',
            user=admin_user,
        )

        # Consumable #10 (SFP+ 10G LR Optical Transceiver)
        item10 = InventoryItem(
            item_name='SFP+ 10G LR Optical Transceiver (10km)',
            item_description='1310nm single-mode duplex LC optical transceiver module',
            category=cat_tel, item_type=InventoryItem.ItemType.CONSUMABLE,
            part_number='SFP-10G-LR-SM', manufacturer='Finisar', model_number='FTLX1475D3BCL',
            unit_of_measurement='Nos', minimum_stock_level=12,
            division=div_lko, department=dept_lko_ofc, railway_line=line_lko_mb,
            station_location='Lucknow Charbagh', storage_location=str_lko_01,
            vendor_name='HFCL Telecom Ltd',
            purchase_order_number='PO/LKO/2026/510',
            purchase_date=today - timedelta(days=75),
        )
        create_inventory_item_with_stock(item10, initial_quantity=60, user=admin_user)

        # Consumable #11 (Low stock OFC Patch Cord)
        item11 = InventoryItem(
            item_name='24F Armoured OFC Patch Cord (15m)',
            item_description='Rodent-proof armoured LC-LC single-mode patch cord',
            category=cat_tel, item_type=InventoryItem.ItemType.CONSUMABLE,
            part_number='OFC-24F-ARM-15', manufacturer='Sterlite Tech', model_number='STL-24LC',
            unit_of_measurement='Nos', minimum_stock_level=15,
            division=div_jp, department=dept_jp_noc, railway_line=line_jp_re,
            station_location='Jaipur Jn', storage_location=str_jp_01,
            vendor_name='Sterlite Technologies',
            purchase_order_number='PO/NWR/2026/220',
            purchase_date=today - timedelta(days=50),
        )
        create_inventory_item_with_stock(item11, initial_quantity=8, user=admin_user)  # Intentional Low Stock!

        # Single-unit serialized #12 (EXFO OTDR)
        item12 = InventoryItem(
            item_name='EXFO FTB-200 OTDR Fiber Analyzer',
            item_description='Dual-wavelength 1310/1550nm optical time domain reflectometer',
            category=cat_tst, item_type=InventoryItem.ItemType.SERIALIZED,
            part_number='EXFO-FTB-730C', serial_number='SN-OTDR-7741', device_serial_number='DEV-OTDR-7741',
            manufacturer='EXFO', model_number='FTB-200-V2',
            unit_of_measurement='Unit', minimum_stock_level=0,
            division=div_lko, department=dept_lko_ofc, railway_line=line_lko_mb,
            station_location='Lucknow Charbagh', storage_location=str_lko_01,
            vendor_name='EXFO India Instruments',
            purchase_order_number='PO/LKO/2026/530',
            purchase_date=today - timedelta(days=100),
            warranty_expiry_date=today + timedelta(days=800),
            warranty_details='2 Years Factory Calibration + Hardware Warranty',
            purchase_order_document=SimpleUploadedFile('po_exfo_otdr.pdf', _sample_pdf('PO/LKO/2026/530 - EXFO OTDR'), content_type='application/pdf'),
            warranty_invoice_document=SimpleUploadedFile('warranty_exfo_otdr.pdf', _sample_pdf('Warranty Calibration - EXFO OTDR'), content_type='application/pdf'),
        )
        create_inventory_item_with_stock(item12, initial_quantity=1, user=admin_user)

        # 2. Outgoing Issues (Overdue, Issued, In Use, Multi-unit Serialized, Cancelled)
        out1 = OutgoingIssue(
            inventory_item=item1, quantity_issued=10,
            recipient_name='Rajesh Kumar', employee_id='EMP-NR-204', email='rajesh.k@railways.gov.in',
            mobile_number='9811223344', designation='SSE (Signaling)',
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Panipat Jn',
            issue_date=today - timedelta(days=20),
            expected_return_date=today - timedelta(days=3),  # Overdue!
            purpose_of_issue='Block section axle counter redundancy upgrade',
            handover_remarks='Issued from Bay A Rack 02',
            delivery_challan_document=SimpleUploadedFile('challan_out1.pdf', _sample_pdf('Delivery Challan - Rajesh Kumar'), content_type='application/pdf'),
            status=OutgoingIssue.Status.IN_USE,
        )
        issue_outgoing_inventory(out1, user=admin_user)

        out2 = OutgoingIssue(
            inventory_item=item2, quantity_issued=1,
            recipient_name='Vikram Rathore', employee_id='EMP-NR-319', email='vikram.r@railways.gov.in',
            mobile_number='9811556677', designation='JE (Signals)',
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Karnal Cabin',
            issue_date=today - timedelta(days=15),
            expected_return_date=today + timedelta(days=30),
            purpose_of_issue='Point No. 14A switch replacement',
            status=OutgoingIssue.Status.ISSUED,
        )
        issue_outgoing_inventory(out2, user=admin_user)

        out3 = OutgoingIssue(
            inventory_item=item8, serial_number='SN-ASR-9001', quantity_issued=1,
            recipient_name='Sandeep Bhatia', employee_id='EMP-NOC-088', email='sbhatia@railways.gov.in',
            mobile_number='9811007788', designation='Chief NOC Engineer',
            division=div_del, department=dept_del_noc, railway_line=line_del_umb,
            station_location='Ambala Cantt MPLS PoP',
            issue_date=today - timedelta(days=8),
            expected_return_date=today + timedelta(days=60),
            purpose_of_issue='Core MPLS router replacement at Ambala PoP',
            handover_remarks='ESD packed with dual PSU',
            status=OutgoingIssue.Status.IN_USE,
        )
        issue_outgoing_inventory(out3, user=admin_user)

        out4 = OutgoingIssue(
            inventory_item=item10, quantity_issued=15,
            recipient_name='Manish Tiwari', employee_id='EMP-LKO-415', email='manish.t@railways.gov.in',
            mobile_number='9839001122', designation='SSE (OFC)',
            division=div_lko, department=dept_lko_ofc, railway_line=line_lko_mb,
            station_location='Bareilly Jn',
            issue_date=today - timedelta(days=12),
            expected_return_date=today + timedelta(days=20),
            purpose_of_issue='10G optical ring migration along LKO-MB corridor',
            status=OutgoingIssue.Status.IN_USE,
        )
        issue_outgoing_inventory(out4, user=admin_user)

        out5 = OutgoingIssue(
            inventory_item=item10, quantity_issued=5,
            recipient_name='Harish Dubey', employee_id='EMP-LKO-490', email='harish.d@railways.gov.in',
            division=div_lko, department=dept_lko_ofc, railway_line=line_lko_mb,
            station_location='Hardoi Relay Room',
            issue_date=today - timedelta(days=6),
            purpose_of_issue='Temporary test patch modules (cancelled)',
            status=OutgoingIssue.Status.ISSUED,
        )
        issue_outgoing_inventory(out5, user=admin_user)
        cancel_outgoing_issue(out5.pk, user=admin_user, reason='Work postponed to next maintenance block')

        # 3. Inward Receipts (Approved via Inspection Gate, Pending Inspection, Received, Partially Accepted via Gate, Rejected)
        inw1 = InwardReceipt(
            inventory_item=item6, item_category=cat_elc,
            inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
            quantity_received=20, received_from='ABB Traction India Ltd',
            source_location='Vadodara Plant', supplier_vendor='ABB Traction India Ltd',
            purchase_order_number='PO-NR-2026-412', invoice_number='INV-ABB-904',
            receiving_division=div_del, department=dept_del_elc, railway_line=line_del_umb,
            receiving_location='Delhi Central S&T Depot',
            received_date=today - timedelta(days=10),
            reason_for_receiving='Annual OHE maintenance procurement',
            item_condition=InventoryItem.Condition.NEW,
            inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
            supporting_document=SimpleUploadedFile('inward_po_abb.pdf', _sample_pdf('Inward PO-NR-2026-412 ABB'), content_type='application/pdf'),
        )
        record_inward_receipt(inw1, user=admin_user)
        inspect_inward_receipt(
            inw1.pk,
            inspection_status=InwardReceipt.InspectionStatus.APPROVED,
            remarks='Verified 20 units against PO-NR-2026-412',
            user=admin_user,
        )

        inw2 = InwardReceipt(
            inventory_item=item7, item_category=cat_sig,
            inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
            quantity_received=12, received_from='Central Electronics Ltd',
            source_location='Sahibabad Works', supplier_vendor='Central Electronics Ltd',
            purchase_order_number='PO-SR-2026-119', invoice_number='CEL-2026-77',
            receiving_division=div_mas, department=dept_mas_st, railway_line=line_mas_bza,
            receiving_location='Chennai Central S&T Store',
            received_date=today - timedelta(days=2),
            reason_for_receiving='Replacement stock for coastal section',
            item_condition=InventoryItem.Condition.NEW,
            inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
        )
        record_inward_receipt(inw2, user=admin_user)

        inw3 = InwardReceipt(
            inventory_item=item10, item_category=cat_tel,
            inward_type=InwardReceipt.InwardType.NEW_PURCHASE,
            quantity_received=20, received_from='HFCL Telecom Ltd',
            source_location='Bhiwadi Optical Works', supplier_vendor='HFCL Telecom Ltd',
            purchase_order_number='PO-LKO-2026-599', invoice_number='HFCL-7721',
            receiving_division=div_lko, department=dept_lko_ofc, railway_line=line_lko_mb,
            receiving_location='Lucknow Central OFC Store',
            received_date=today - timedelta(days=1),
            reason_for_receiving='Optical SFP replenishment batch',
            item_condition=InventoryItem.Condition.NEW,
            inspection_status=InwardReceipt.InspectionStatus.RECEIVED,
        )
        record_inward_receipt(inw3, user=admin_user)

        inw4 = InwardReceipt(
            inventory_item=item11, item_category=cat_tel,
            inward_type=InwardReceipt.InwardType.REPLACEMENT,
            quantity_received=10,
            received_from='Sterlite Technologies', source_location='Aurangabad Works',
            supplier_vendor='Sterlite Technologies',
            purchase_order_number='PO-JP-2026-308', invoice_number='STL-8841',
            receiving_division=div_jp, department=dept_jp_noc, railway_line=line_jp_re,
            receiving_location='Jaipur Telecom Depot',
            received_date=today - timedelta(days=4),
            reason_for_receiving='Warranty replacement patch cords (4 failed insertion loss test)',
            item_condition=InventoryItem.Condition.NEW,
            inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
        )
        record_inward_receipt(inw4, user=admin_user)
        inspect_inward_receipt(
            inw4.pk,
            inspection_status=InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
            accepted_quantity=6,
            remarks='6 units passed OTDR loss threshold; 4 rejected back to vendor',
            user=admin_user,
        )

        inw5 = InwardReceipt(
            inventory_item=item1, item_category=cat_sig,
            inward_type=InwardReceipt.InwardType.AFTER_REPAIR,
            quantity_received=3,
            received_from='Regional Signal Repair Shop', source_location='Ghaziabad Workshop',
            receiving_division=div_del, department=dept_del_st, railway_line=line_del_umb,
            receiving_location='Delhi Central S&T Depot',
            received_date=today - timedelta(days=7),
            reason_for_receiving='Returned post-repair lot (failed bench burn-in check)',
            item_condition=InventoryItem.Condition.FAULTY,
            inspection_status=InwardReceipt.InspectionStatus.PENDING_INSPECTION,
        )
        record_inward_receipt(inw5, user=admin_user)
        inspect_inward_receipt(
            inw5.pk,
            inspection_status=InwardReceipt.InspectionStatus.REJECTED,
            remarks='Failed 24-hour thermal bench test; returned to workshop',
            user=admin_user,
        )

        # 4. Returned & Faulty Workflows (Pending Inspection, Confirmed Faulty, Under Repair, Sent to Vendor, Ready for Reuse, Scrapped)
        ret1 = ReturnedFaultyItem(
            inventory_item=item1, outgoing_issue=out1, returned_quantity=2,
            return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            returned_by_name='Rajesh Kumar', employee_id='EMP-NR-204', email='rajesh.k@railways.gov.in',
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Panipat Jn', return_date=today - timedelta(days=5),
            reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
            fault_description='Channel-B voltage drift detected during relay room self-test',
            physical_condition=InventoryItem.Condition.FAULTY,
            supporting_document=SimpleUploadedFile('mrn_ret1.pdf', _sample_pdf('MRN - Rajesh Kumar Voltage Drift'), content_type='application/pdf'),
        )
        record_return_and_faulty(ret1, user=admin_user)
        transition_return_repair_status(
            ret1.pk,
            new_status=ReturnedFaultyItem.RepairStatus.UNDER_REPAIR,
            inspection_remarks='Confirmed faulty on test bench; assigned to S&T workshop',
            user=admin_user,
        )

        ret2 = ReturnedFaultyItem(
            inventory_item=item1, outgoing_issue=out1, returned_quantity=1,
            return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            returned_by_name='Rajesh Kumar', employee_id='EMP-NR-204', email='rajesh.k@railways.gov.in',
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Panipat Jn', return_date=today - timedelta(days=4),
            reason_for_return=ReturnedFaultyItem.ReturnReason.PHYSICALLY_DAMAGED,
            fault_description='Cracked backplane connector pins',
            physical_condition=InventoryItem.Condition.DAMAGED,
        )
        record_return_and_faulty(ret2, user=admin_user)
        transition_return_repair_status(
            ret2.pk,
            new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY,
            inspection_remarks='Connector housing damaged; awaiting condemnation or vendor quote',
            user=admin_user,
        )

        ret3 = ReturnedFaultyItem(
            inventory_item=item1, outgoing_issue=out1, returned_quantity=1,
            return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            returned_by_name='Rajesh Kumar', employee_id='EMP-NR-204', email='rajesh.k@railways.gov.in',
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Panipat Jn', return_date=today - timedelta(days=1),
            reason_for_return=ReturnedFaultyItem.ReturnReason.EXCESS_INVENTORY,
            fault_description='Surplus spare unit returned unused',
            physical_condition=InventoryItem.Condition.GOOD,
        )
        record_return_and_faulty(ret3, user=admin_user)

        ret4 = ReturnedFaultyItem(
            inventory_item=item10, outgoing_issue=out4, returned_quantity=3,
            return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            returned_by_name='Manish Tiwari', employee_id='EMP-LKO-415', email='manish.t@railways.gov.in',
            division=div_lko, department=dept_lko_ofc, railway_line=line_lko_mb,
            station_location='Bareilly Jn', return_date=today - timedelta(days=6),
            reason_for_return=ReturnedFaultyItem.ReturnReason.NOT_WORKING,
            fault_description='Low optical Rx sensitivity (-24 dBm); ferrule cleaning & calibration required',
            physical_condition=InventoryItem.Condition.FAIR,
        )
        record_return_and_faulty(ret4, user=admin_user)
        transition_return_repair_status(ret4.pk, new_status=ReturnedFaultyItem.RepairStatus.UNDER_REPAIR, inspection_remarks='Cleaned optical ferrules', user=admin_user)
        transition_return_repair_status(ret4.pk, new_status=ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED, inspection_remarks='Tx/Rx power verified within spec', user=admin_user)
        transition_return_repair_status(ret4.pk, new_status=ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE, inspection_remarks='Approved back into usable stock', final_remarks='Restocked in LKO Central OFC Store', user=admin_user)

        ret5 = ReturnedFaultyItem(
            inventory_item=item1, outgoing_issue=out1, returned_quantity=1,
            return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            returned_by_name='Rajesh Kumar', employee_id='EMP-NR-204', email='rajesh.k@railways.gov.in',
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Panipat Jn', return_date=today - timedelta(days=3),
            reason_for_return=ReturnedFaultyItem.ReturnReason.REPLACEMENT_REQUIRED,
            fault_description='MCU firmware watchdog reset loop; shipped to Siemens OEM lab',
            physical_condition=InventoryItem.Condition.FAULTY,
        )
        record_return_and_faulty(ret5, user=admin_user)
        transition_return_repair_status(
            ret5.pk,
            new_status=ReturnedFaultyItem.RepairStatus.SENT_TO_VENDOR,
            inspection_remarks='Dispatched to Siemens Noida repair depot under RMA-2026-44',
            user=admin_user,
        )

        ret6 = ReturnedFaultyItem(
            inventory_item=item4, returned_quantity=5,
            return_source=ReturnedFaultyItem.ReturnSource.FROM_STORE,
            returned_by_name='D. Yadav', employee_id='EMP-TRK-091',
            division=div_del, department=dept_del_trk, railway_line=line_del_agc,
            station_location='Tughlakabad', return_date=today - timedelta(days=9),
            reason_for_return=ReturnedFaultyItem.ReturnReason.END_OF_SERVICE_LIFE,
            fault_description='Corroded clips from coastal moisture exposure; condemned',
            physical_condition=InventoryItem.Condition.BEYOND_REPAIR,
        )
        record_return_and_faulty(ret6, user=admin_user)
        transition_return_repair_status(ret6.pk, new_status=ReturnedFaultyItem.RepairStatus.BEYOND_REPAIR, inspection_remarks='Metal fatigue beyond tolerance', user=admin_user)
        transition_return_repair_status(ret6.pk, new_status=ReturnedFaultyItem.RepairStatus.SCRAPPED, inspection_remarks='Board-approved scrap disposal', final_remarks='Condemned & moved to scrap lot', user=admin_user)

        ret7 = ReturnedFaultyItem(
            inventory_item=item1, outgoing_issue=out1, returned_quantity=1,
            return_source=ReturnedFaultyItem.ReturnSource.FROM_ISSUED,
            returned_by_name='Rajesh Kumar', employee_id='EMP-NR-204', email='rajesh.k@railways.gov.in',
            division=div_del, department=dept_del_st, railway_line=line_del_umb,
            station_location='Panipat Jn', return_date=today - timedelta(days=2),
            reason_for_return=ReturnedFaultyItem.ReturnReason.FAULTY_EQUIPMENT,
            fault_description='Power rail capacitor replaced in depot bench; repaired unit auto-restored to available stock',
            physical_condition=InventoryItem.Condition.FAULTY,
        )
        record_return_and_faulty(ret7, user=admin_user)
        transition_return_repair_status(ret7.pk, new_status=ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY, inspection_remarks='Faulty power regulator verified', user=admin_user)
        transition_return_repair_status(ret7.pk, new_status=ReturnedFaultyItem.RepairStatus.UNDER_REPAIR, inspection_remarks='Replaced capacitor and re-soldered rail', user=admin_user)
        transition_return_repair_status(ret7.pk, new_status=ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED, inspection_remarks='Burn-in test passed; unit back in Available Stock', user=admin_user)

        # 5. Inter-Territory Transfers (In Transit, Received, Approved, Pending Approval, Cancelled)
        trf1 = InterDivisionTransfer(
            inventory_item=item6, quantity_transferred=10,
            sending_division=div_del, sending_department=dept_del_elc, sending_location='Delhi Central S&T Depot',
            receiving_division=div_bct, receiving_department=dept_bct_trk, receiving_location='Mahalaxmi General Stores',
            receiving_storage_location=str_bct_01,
            transfer_date=today - timedelta(days=3),
            transfer_reason='Urgent OHE insulator replenishment for Western suburban section',
            str_document=SimpleUploadedFile('str_trf1.pdf', _sample_pdf('STR-00001 - OHE Insulators NR-DEL to WR-BCT'), content_type='application/pdf'),
        )
        create_inter_division_transfer(trf1, user=admin_user)
        approve_inter_division_transfer(trf1.pk, user=admin_user)
        dispatch_inter_division_transfer(trf1.pk, dispatch_remarks='Dispatched via Parcel Express #12952', user=admin_user)

        trf2 = InterDivisionTransfer(
            inventory_item=item1, quantity_transferred=5,
            sending_division=div_del, sending_department=dept_del_st, sending_location='Delhi Central S&T Depot',
            receiving_division=div_bct, receiving_department=dept_bct_st, receiving_location='Mahalaxmi General Stores',
            receiving_storage_location=str_bct_01,
            transfer_date=today - timedelta(days=12),
            transfer_reason='Standardizing axle counter spares in Western Mumbai territory',
        )
        create_inter_division_transfer(trf2, user=admin_user)
        approve_inter_division_transfer(trf2.pk, user=admin_user)
        dispatch_inter_division_transfer(trf2.pk, dispatch_remarks='Dispatched via Goods Consignment #8841', user=admin_user)
        receive_inter_division_transfer(trf2.pk, receiving_remarks='Verified and binned in Mahalaxmi Stores', user=admin_user)

        trf3 = InterDivisionTransfer(
            inventory_item=item10, quantity_transferred=8,
            sending_division=div_lko, sending_department=dept_lko_ofc, sending_location='Lucknow Central OFC Store',
            receiving_division=div_jp, receiving_department=dept_jp_noc, receiving_location='Jaipur Telecom Depot',
            receiving_storage_location=str_jp_01,
            transfer_date=today - timedelta(days=2),
            transfer_reason='Jaipur-Rewari optical ring SFP+ 10G capacity augmentation',
        )
        create_inter_division_transfer(trf3, user=admin_user)
        approve_inter_division_transfer(trf3.pk, user=admin_user)

        trf4 = InterDivisionTransfer(
            inventory_item=item12, quantity_transferred=1,
            sending_division=div_lko, sending_department=dept_lko_ofc, sending_location='Lucknow Central OFC Store',
            receiving_division=div_del, receiving_department=dept_del_noc, receiving_location='Delhi NOC Core Vault',
            receiving_storage_location=str_del_noc,
            transfer_date=today,
            transfer_reason='Temporary fiber fault localization sweep on DEL-UMB mainline',
        )
        create_inter_division_transfer(trf4, user=admin_user)

        trf5 = InterDivisionTransfer(
            inventory_item=item6, quantity_transferred=5,
            sending_division=div_del, sending_department=dept_del_elc, sending_location='Delhi Central S&T Depot',
            receiving_division=div_mas, receiving_department=dept_mas_st, receiving_location='Chennai Central Store',
            transfer_date=today - timedelta(days=5),
            transfer_reason='Emergency coastal traction backup (requisition withdrawn)',
        )
        create_inter_division_transfer(trf5, user=admin_user)
        reject_or_cancel_transfer(trf5.pk, new_status=InterDivisionTransfer.Status.CANCELLED, remarks='Southern Chennai sourced locally', user=admin_user)

        # 6. Pre-shared & Admin-only reports
        GeneratedReport.objects.create(
            report_type=GeneratedReport.ReportType.DIVISION_WISE,
            title='Monthly Territory-Wise Stock Summary (Shared)',
            filters_json={},
            row_count=5,
            summary_notes='Executive stock distribution across all 5 active railway/NOC territories.',
            is_shared_with_viewers=True,
            generated_by=admin_user,
        )
        GeneratedReport.objects.create(
            report_type=GeneratedReport.ReportType.LOW_STOCK,
            title='Critical Low-Stock Spares Alert (Shared)',
            filters_json={},
            row_count=2,
            summary_notes='Items below minimum threshold requiring immediate procurement.',
            is_shared_with_viewers=True,
            generated_by=admin_user,
        )
        GeneratedReport.objects.create(
            report_type=GeneratedReport.ReportType.COMPLETE_INVENTORY,
            title='Complete Network Inventory Audit (Admin)',
            filters_json={},
            row_count=InventoryItem.objects.count(),
            summary_notes='Full asset register including PO, warranty, and multi-bucket quantities.',
            is_shared_with_viewers=False,
            generated_by=admin_user,
        )

        self.stdout.write(self.style.SUCCESS(
            'Successfully seeded comprehensive railway & MPLS NOC sample data, documents, serials, and Excel templates.'
        ))
