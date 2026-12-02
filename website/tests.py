from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User

from .models import CompanyInfo, ContactInquiry, WebsiteGallery, WebsiteProduct


VALID = {
    'name': 'Ram Sharma',
    'email': 'ram@example.com',
    'phone': '98-4123 4567',
    'subject': 'Place an order',
    'message': 'I need 20 jars every week for my office.',
}


class PageTests(TestCase):

    def test_all_pages_render_with_shared_layout(self):
        for name in ('home', 'about', 'services', 'contact'):
            r = self.client.get(reverse(f'website:{name}'))
            self.assertEqual(r.status_code, 200, name)
            # shared navbar, footer and stylesheet
            self.assertContains(r, 'id="siteNav"')
            self.assertContains(r, 'class="site-footer"')
            self.assertContains(r, 'website/css/site.css')
            self.assertContains(r, 'aria-current="page"')
            # dummy contact details are gone
            self.assertNotContains(r, '12345678901')
            self.assertNotContains(r, 'email@gmail.com')

    def test_fallback_products_then_database_products(self):
        r = self.client.get(reverse('website:services'))
        self.assertContains(r, '20 Liter Jar')

        WebsiteProduct.objects.create(name='Mineral 2L', description='Big bottle')
        r = self.client.get(reverse('website:services'))
        self.assertContains(r, 'Mineral 2L')
        self.assertNotContains(r, '20 Liter Jar')

    def test_company_info_used_everywhere(self):
        CompanyInfo.objects.create(
            company_name='Panchamul', phone='+977 9800000000',
            email='hello@panchamul.com', address='Baglung',
        )
        for name in ('home', 'about', 'services', 'contact'):
            r = self.client.get(reverse(f'website:{name}'))
            self.assertContains(r, 'hello@panchamul.com')
            self.assertContains(r, 'tel:+9779800000000')

    def test_gallery_and_certificates_replace_placeholders(self):
        r = self.client.get(reverse('website:home'))
        self.assertContains(r, 'Our Quality Promise')
        WebsiteGallery.objects.create(title='ISO', image='website/gallery/x.png', category='CERTIFICATE')
        r = self.client.get(reverse('website:home'))
        self.assertContains(r, 'Certifications')
        self.assertContains(r, 'alt="ISO"')


@override_settings(EMAIL_HOST_USER='owner@example.com')
class ContactFormTests(TestCase):

    def test_valid_message_is_saved_and_emailed(self):
        r = self.client.post(reverse('website:contact'), VALID, follow=True)
        self.assertContains(r, 'Your message has been sent')

        inquiry = ContactInquiry.objects.get()
        self.assertEqual(inquiry.name, 'Ram Sharma')
        self.assertEqual(inquiry.phone, '9841234567')
        self.assertEqual(inquiry.subject, 'Place an order')

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['owner@example.com'])
        self.assertEqual(mail.outbox[0].reply_to, ['ram@example.com'])

    def test_invalid_input_shows_errors_and_keeps_values(self):
        r = self.client.post(reverse('website:contact'), {**VALID, 'email': 'nope', 'phone': '12'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Please enter a valid email address.')
        self.assertContains(r, 'Please enter a valid phone number')
        self.assertContains(r, 'value="Ram Sharma"')
        self.assertFalse(ContactInquiry.objects.exists())

    def test_subject_preselected_from_link(self):
        r = self.client.get(reverse('website:contact') + '?subject=distributor')
        self.assertContains(r, '<option value="Become a distributor" selected>')

    def test_honeypot_saves_nothing(self):
        r = self.client.post(reverse('website:contact'), {**VALID, 'website': 'http://spam'}, follow=True)
        self.assertContains(r, 'Your message has been sent')
        self.assertFalse(ContactInquiry.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_rate_limited(self):
        for _ in range(3):
            self.client.post(reverse('website:contact'), VALID)
        r = self.client.post(reverse('website:contact'), VALID, follow=True)
        self.assertContains(r, 'Please wait a few minutes')
        self.assertEqual(ContactInquiry.objects.count(), 3)


class InquiryAdminTests(TestCase):

    def setUp(self):
        self.inquiry = ContactInquiry.objects.create(
            name='Sita', phone='9800000000', message='Hello there, please call me.'
        )
        User.objects.create_user('admin', password='pw', role='SUPER_ADMIN')
        User.objects.create_user('staff', password='pw', role='COMPANY_STAFF')

    def test_only_super_admin(self):
        self.client.login(username='staff', password='pw')
        self.assertEqual(self.client.get(reverse('website:inquiry_list')).status_code, 403)

    def test_list_badge_and_mark_read(self):
        self.client.login(username='admin', password='pw')

        r = self.client.get(reverse('super_dashboard'))
        self.assertContains(r, 'badge bg-danger ms-1">1<')

        r = self.client.get(reverse('website:inquiry_list'))
        self.assertContains(r, 'Hello there, please call me.')

        self.client.post(reverse('website:inquiry_toggle_read', args=[self.inquiry.pk]))
        self.inquiry.refresh_from_db()
        self.assertTrue(self.inquiry.is_read)

        self.client.post(reverse('website:inquiry_delete', args=[self.inquiry.pk]))
        self.assertFalse(ContactInquiry.objects.exists())
