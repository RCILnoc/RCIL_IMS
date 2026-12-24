from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import CustomUser
from audit.models import ActivityLog
from departments.models import Department
from divisions.models import Division


class UserManagementTests(TestCase):
    """Tests user provisioning, validation, password reset, and case-insensitive login."""

    def setUp(self):
        self.admin = CustomUser.objects.create_user(
            username='AdminMaster',
            password='StrongPassword@123',
            role=CustomUser.Role.ADMIN,
        )
        self.div_a = Division.objects.create(
            division_name='Northern Division',
            division_code='NR-DEL',
            railway_zone='Northern Railway',
            location='New Delhi',
            in_charge='Chief A',
        )
        self.div_b = Division.objects.create(
            division_name='Western Division',
            division_code='WR-MUM',
            railway_zone='Western Railway',
            location='Mumbai',
            in_charge='Chief B',
        )
        self.dept_a = Department.objects.create(
            division=self.div_a,
            department_name='Signal & Telecom',
            department_code='ST',
            in_charge='Head A',
        )
        self.dept_b = Department.objects.create(
            division=self.div_b,
            department_name='IT',
            department_code='IT',
            in_charge='Head B',
        )

    def test_create_user_page_disables_browser_autofill_and_shows_password_toggles(self):
        client = Client()
        client.force_login(self.admin)
        resp = client.get(reverse('accounts:user_create'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'autocomplete="off"')
        self.assertContains(resp, 'autocomplete="new-password"')
        self.assertContains(resp, 'toggle-password-btn')
        self.assertNotContains(resp, 'autocomplete="username"')

    def test_admin_can_create_user_with_name_similar_initial_password_and_login(self):
        client = Client()
        client.force_login(self.admin)
        resp = client.post(
            reverse('accounts:user_create'),
            {
                'username': 'Rajesh.Kumar',
                'first_name': 'Rajesh',
                'last_name': 'Kumar',
                'email': 'rajesh@railways.gov.in',
                'role': CustomUser.Role.VIEWER,
                'employee_id': 'EMP-101',
                'designation': 'NOC Engineer',
                'phone_number': '9876543210',
                'division': self.div_a.pk,
                'department': self.dept_a.pk,
                'is_active': 'on',
                'password1': 'Rajesh@2026',
                'password2': 'Rajesh@2026',
            },
        )
        self.assertEqual(resp.status_code, 302)
        created = CustomUser.objects.get(username='Rajesh.Kumar')
        self.assertEqual(created.role, CustomUser.Role.VIEWER)
        self.assertTrue(created.is_active)
        self.assertEqual(created.division_id, self.div_a.pk)
        self.assertEqual(created.department_id, self.dept_a.pk)
        self.assertTrue(
            ActivityLog.objects.filter(
                action=ActivityLog.Action.USER_MANAGE,
                transaction_id='Rajesh.Kumar',
            ).exists()
        )

        # New user can sign in with case-insensitive username
        user_client = Client()
        login_resp = user_client.post(
            reverse('accounts:login'),
            {'username': 'rajesh.kumar', 'password': 'Rajesh@2026'},
        )
        self.assertEqual(login_resp.status_code, 302)
        self.assertEqual(int(user_client.session['_auth_user_id']), created.pk)

    def test_create_user_rejects_duplicate_spaces_weak_and_mismatched_passwords(self):
        client = Client()
        client.force_login(self.admin)

        # Case-insensitive duplicate username
        dup_resp = client.post(
            reverse('accounts:user_create'),
            {
                'username': 'adminmaster',
                'role': CustomUser.Role.VIEWER,
                'is_active': 'on',
                'password1': 'ValidPass@2026',
                'password2': 'ValidPass@2026',
            },
        )
        self.assertEqual(dup_resp.status_code, 200)
        self.assertIn('username', dup_resp.context['form'].errors)
        self.assertContains(dup_resp, 'Unable to save user account.')
        self.assertContains(dup_resp, 'is-invalid')

        # Spaces in username + short numeric password + mismatch
        bad_resp = client.post(
            reverse('accounts:user_create'),
            {
                'username': 'Rahul Sharma',
                'role': CustomUser.Role.VIEWER,
                'is_active': 'on',
                'password1': '123456',
                'password2': '654321',
            },
        )
        self.assertEqual(bad_resp.status_code, 200)
        errors = bad_resp.context['form'].errors
        self.assertIn('username', errors)
        self.assertIn('password1', errors)
        self.assertIn('password2', errors)

    def test_division_department_mismatch_and_edit_duplicate_rejected(self):
        client = Client()
        client.force_login(self.admin)
        other = CustomUser.objects.create_user(
            username='viewer_one',
            password='ValidPass@2026',
            role=CustomUser.Role.VIEWER,
        )

        # Mismatched department on create
        mismatch_resp = client.post(
            reverse('accounts:user_create'),
            {
                'username': 'noc_user2',
                'role': CustomUser.Role.VIEWER,
                'division': self.div_a.pk,
                'department': self.dept_b.pk,
                'is_active': 'on',
                'password1': 'ValidPass@2026',
                'password2': 'ValidPass@2026',
            },
        )
        self.assertEqual(mismatch_resp.status_code, 200)
        self.assertIn('department', mismatch_resp.context['form'].errors)

        # Case-insensitive duplicate username on edit
        edit_dup_resp = client.post(
            reverse('accounts:user_edit', args=[other.pk]),
            {
                'username': 'adminmaster',
                'role': CustomUser.Role.VIEWER,
                'is_active': 'on',
            },
        )
        self.assertEqual(edit_dup_resp.status_code, 200)
        self.assertIn('username', edit_dup_resp.context['form'].errors)

    def test_admin_reset_password_allows_valid_password_and_rejects_weak(self):
        client = Client()
        client.force_login(self.admin)
        target = CustomUser.objects.create_user(
            username='suresh',
            password='OldPassword@2026',
            role=CustomUser.Role.VIEWER,
        )

        weak_resp = client.post(
            reverse('accounts:user_reset_password', args=[target.pk]),
            {'new_password1': '12345', 'new_password2': '12345'},
        )
        self.assertEqual(weak_resp.status_code, 200)
        self.assertIn('new_password1', weak_resp.context['form'].errors)

        ok_resp = client.post(
            reverse('accounts:user_reset_password', args=[target.pk]),
            {'new_password1': 'Suresh@2026', 'new_password2': 'Suresh@2026'},
        )
        self.assertEqual(ok_resp.status_code, 302)
        target.refresh_from_db()
        self.assertTrue(target.check_password('Suresh@2026'))
