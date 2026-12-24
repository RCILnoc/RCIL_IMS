import tempfile
from pathlib import Path

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from accounts.models import CustomUser
from imports_exports.models import ExcelImportLog
from imports_exports.services import parse_and_validate_excel
from inventory.utils import validate_upload_size


class ProductionReadinessTests(TransactionTestCase):
    """Tests for media access control, login throttling, upload limits, and UI templates."""

    def setUp(self):
        cache.clear()
        self.admin = CustomUser.objects.create_user(
            username='prod_admin',
            password='StrongPassword@123',
            role=CustomUser.Role.ADMIN,
        )
        self.viewer = CustomUser.objects.create_user(
            username='prod_viewer',
            password='StrongPassword@123',
            role=CustomUser.Role.VIEWER,
        )

    def tearDown(self):
        cache.clear()

    @override_settings(DEBUG=False)
    def test_protected_media_serving_requires_login_and_blocks_staging(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            media_root = Path(tmp_dir)
            doc_dir = media_root / 'inward_docs'
            doc_dir.mkdir(parents=True)
            (doc_dir / 'invoice.txt').write_text('rail-invoice-content', encoding='utf-8')

            staging_dir = media_root / 'import_staging'
            staging_dir.mkdir(parents=True)
            (staging_dir / 'secret_batch.json').write_text('{"rows": []}', encoding='utf-8')

            with override_settings(MEDIA_ROOT=media_root):
                anon = Client()
                anon_resp = anon.get('/media/inward_docs/invoice.txt')
                self.assertEqual(anon_resp.status_code, 302)
                self.assertIn('/accounts/login/', anon_resp.url)

                viewer_client = Client()
                viewer_client.force_login(self.viewer)
                ok_resp = viewer_client.get('/media/inward_docs/invoice.txt')
                self.assertEqual(ok_resp.status_code, 200)
                self.assertEqual(b''.join(ok_resp.streaming_content), b'rail-invoice-content')
                ok_resp.close()

                staging_resp = viewer_client.get('/media/import_staging/secret_batch.json')
                self.assertEqual(staging_resp.status_code, 404)

                traversal_resp = viewer_client.get('/media/..\\..\\settings.py')
                self.assertEqual(traversal_resp.status_code, 404)

    @override_settings(LOGIN_RATE_LIMIT_MAX_ATTEMPTS=3, LOGIN_RATE_LIMIT_WINDOW_SECONDS=120)
    def test_login_rate_limiting_blocks_after_repeated_failures(self):
        client = Client()
        login_url = reverse('accounts:login')

        for _ in range(3):
            resp = client.post(
                login_url,
                {'username': 'prod_admin', 'password': 'WrongPassword'},
                REMOTE_ADDR='10.10.1.25',
            )
            self.assertEqual(resp.status_code, 200)

        # 4th attempt is throttled, even if client spoofs X-Forwarded-For when proxy mode is off
        throttled = client.post(
            login_url,
            {'username': 'prod_admin', 'password': 'StrongPassword@123'},
            REMOTE_ADDR='10.10.1.25',
            HTTP_X_FORWARDED_FOR='10.10.1.99',
        )
        self.assertEqual(throttled.status_code, 429)
        self.assertContains(throttled, 'Too many failed sign-in attempts', status_code=429)

        # Different IP can still authenticate cleanly
        clean_login = client.post(
            login_url,
            {'username': 'prod_admin', 'password': 'StrongPassword@123'},
            REMOTE_ADDR='10.10.1.26',
        )
        self.assertEqual(clean_login.status_code, 302)

    def test_upload_size_validator_and_excel_limit(self):
        small = SimpleUploadedFile('ok.pdf', b'abc', content_type='application/pdf')
        self.assertEqual(validate_upload_size(small, max_bytes=1024), small)

        oversized = SimpleUploadedFile('big.pdf', b'x' * 2048, content_type='application/pdf')
        with self.assertRaises(ValidationError):
            validate_upload_size(oversized, max_bytes=1024, label='Supporting document')

        with override_settings(MAX_UPLOAD_FILE_BYTES=1024):
            big_excel = SimpleUploadedFile(
                'big.xlsx',
                b'x' * 2048,
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )
            with self.assertRaises(ValidationError):
                parse_and_validate_excel(big_excel, ExcelImportLog.ImportType.INVENTORY_MASTER, self.admin)

    def test_500_template_renders_standalone_without_request_context(self):
        html = render_to_string('500.html')
        self.assertIn('Internal Server Error', html)
        self.assertIn('logs/railway_inventory.log', html)

    def test_ui_enhancements_and_role_specific_controls(self):
        anon = Client()
        login_resp = anon.get(reverse('accounts:login'))
        self.assertEqual(login_resp.status_code, 200)
        self.assertContains(login_resp, 'togglePasswordBtn')
        self.assertContains(login_resp, 'RailTel MPLS NOC Inventory Portal')

        admin_client = Client()
        admin_client.force_login(self.admin)
        admin_dash = admin_client.get(reverse('dashboard:index'))
        self.assertEqual(admin_dash.status_code, 200)
        self.assertContains(admin_dash, 'Quick Action')
        self.assertContains(admin_dash, 'search-kbd')

        viewer_client = Client()
        viewer_client.force_login(self.viewer)
        viewer_dash = viewer_client.get(reverse('dashboard:index'))
        self.assertEqual(viewer_dash.status_code, 200)
        self.assertNotContains(viewer_dash, 'Quick Action')
