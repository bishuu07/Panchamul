import re

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from dealers.models import Dealer, DealerProfile

from .models import User


class PasswordResetTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            'staff', email='staff@example.com', password='Old-pass-123',
            role='COMPANY_STAFF'
        )

    def test_full_reset_flow(self):
        login = self.client.get(reverse('login'))
        self.assertContains(login, reverse('password_reset'))

        r = self.client.post(reverse('password_reset'), {'email': 'staff@example.com'})
        self.assertRedirects(r, reverse('password_reset_done'))

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, 'Reset your Panchamul ERP password')
        link = re.search(r'https?://\S+/reset/\S+/', mail.outbox[0].body).group(0)
        path = link.split('testserver', 1)[1]

        # Django redirects the token URL to a session-backed "set-password" URL.
        r = self.client.get(path, follow=True)
        self.assertContains(r, 'Create New Password')
        set_url = r.redirect_chain[-1][0]

        r = self.client.post(set_url, {
            'new_password1': 'Brand-new-456',
            'new_password2': 'Brand-new-456',
        })
        self.assertRedirects(r, reverse('password_reset_complete'))

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Brand-new-456'))

        # The link can't be used twice.
        r = self.client.get(path, follow=True)
        self.assertContains(r, 'Invalid or Expired Link')

    def test_unknown_email_sends_nothing_but_looks_the_same(self):
        r = self.client.post(reverse('password_reset'), {'email': 'nobody@example.com'})
        self.assertRedirects(r, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 0)


class PasswordChangeTests(TestCase):

    def setUp(self):
        self.staff = User.objects.create_user(
            'staff', password='Old-pass-123', role='COMPANY_STAFF'
        )
        self.dealer_user = User.objects.create_user(
            'dealer', password='Old-pass-123', role='DEALER_ADMIN'
        )
        DealerProfile.objects.create(
            dealer=Dealer.objects.create(name='D', address='x', phone='1'),
            admin_user=self.dealer_user,
        )

    def test_requires_login(self):
        r = self.client.get(reverse('password_change'))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r['Location'].startswith(reverse('login')))

    def test_uses_layout_for_role(self):
        self.client.login(username='staff', password='Old-pass-123')
        r = self.client.get(reverse('password_change'))
        self.assertTemplateUsed(r, 'dashboard/base.html')

        self.client.login(username='dealer', password='Old-pass-123')
        r = self.client.get(reverse('password_change'))
        self.assertTemplateUsed(r, 'dashboard/dealer_base.html')

    def test_wrong_old_password_is_rejected(self):
        self.client.login(username='staff', password='Old-pass-123')
        r = self.client.post(reverse('password_change'), {
            'old_password': 'wrong',
            'new_password1': 'Brand-new-456',
            'new_password2': 'Brand-new-456',
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'is-invalid')
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password('Old-pass-123'))

    def test_change_keeps_user_signed_in(self):
        self.client.login(username='staff', password='Old-pass-123')
        r = self.client.post(reverse('password_change'), {
            'old_password': 'Old-pass-123',
            'new_password1': 'Brand-new-456',
            'new_password2': 'Brand-new-456',
        })
        self.assertRedirects(r, reverse('password_change_done'))
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password('Brand-new-456'))

        # still logged in
        r = self.client.get(reverse('staff_dashboard'))
        self.assertEqual(r.status_code, 200)
