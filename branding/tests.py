import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import ModulePermission, User

from .models import BrandingOption, BrandingRequest


TEMP_MEDIA = tempfile.mkdtemp()

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa75\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82"
)


@override_settings(MEDIA_ROOT=TEMP_MEDIA, EMAIL_HOST_USER="owner@example.com")
class BrandingTestCase(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        self.carton = BrandingOption.objects.create(
            name="500 ml bottle", pieces_per_carton=24,
            pricing_unit=BrandingOption.PER_CARTON, price=Decimal("480"), minimum_cartons=10,
        )
        self.piece = BrandingOption.objects.create(
            name="1 liter bottle", pieces_per_carton=12,
            pricing_unit=BrandingOption.PER_PIECE, price=Decimal("30"), minimum_cartons=5,
        )

    def data(self, **extra):
        return {
            "business_name": "Himalayan Kitchen",
            "contact_person": "Sita Gurung",
            "phone": "9841234567",
            "email": "sita@example.com",
            "address": "Lakeside, Pokhara",
            "option": self.carton.pk,
            "cartons": "20",
            "label_text": "Himalayan Kitchen – Lakeside",
            **extra,
        }


class PricingTests(BrandingTestCase):

    def test_per_carton_and_per_piece_math(self):
        self.assertEqual(self.carton.carton_price, Decimal("480"))
        self.assertEqual(self.carton.piece_price, Decimal("20.00"))
        self.assertEqual(self.carton.estimate(20), Decimal("9600"))

        self.assertEqual(self.piece.carton_price, Decimal("360"))
        self.assertEqual(self.piece.piece_price, Decimal("30"))
        self.assertEqual(self.piece.estimate(5), Decimal("1800"))


class ApplyTests(BrandingTestCase):

    def test_page_shows_options_and_prices(self):
        r = self.client.get(reverse("branding:apply"))
        self.assertContains(r, "500 ml bottle")
        self.assertContains(r, "Rs. 480.00")
        self.assertContains(r, "/ bottle")

    def test_hidden_options_not_offered(self):
        self.piece.is_active = False
        self.piece.save()
        r = self.client.get(reverse("branding:apply"))
        self.assertNotContains(r, "1 liter bottle")
        r = self.client.post(reverse("branding:apply"), self.data(option=self.piece.pk, cartons="5"))
        self.assertFalse(BrandingRequest.objects.exists())

    def test_no_options_shows_coming_soon(self):
        BrandingOption.objects.update(is_active=False)
        self.assertContains(self.client.get(reverse("branding:apply")), "coming soon")

    def test_submit_with_label_file(self):
        label = SimpleUploadedFile("logo.png", PNG, content_type="image/png")
        r = self.client.post(reverse("branding:apply"), self.data(label_file=label), follow=True)

        req = BrandingRequest.objects.get()
        self.assertContains(r, req.reference)
        self.assertTrue(req.reference.startswith("BR-"))
        self.assertEqual(req.estimated_total, Decimal("9600"))
        self.assertEqual(req.total_pieces, 480)
        self.assertTrue(req.label_file.name.endswith(".png"))

        # company gets the request (with the label attached), customer gets a confirmation
        to = {tuple(m.to) for m in mail.outbox}
        self.assertEqual(to, {("owner@example.com",), ("sita@example.com",)})
        company_mail = next(m for m in mail.outbox if m.to == ["owner@example.com"])
        self.assertEqual(len(company_mail.attachments), 1)
        self.assertEqual(company_mail.reply_to, ["sita@example.com"])

    def test_per_piece_estimate(self):
        self.client.post(reverse("branding:apply"), self.data(option=self.piece.pk, cartons="10"))
        req = BrandingRequest.objects.get()
        self.assertEqual(req.estimated_total, Decimal("3600"))  # 10 × 12 × 30
        self.assertEqual(req.pricing_unit, BrandingOption.PER_PIECE)

    def test_price_change_does_not_alter_existing_request(self):
        self.client.post(reverse("branding:apply"), self.data())
        self.carton.price = Decimal("999")
        self.carton.save()
        req = BrandingRequest.objects.get()
        self.assertEqual(req.unit_price, Decimal("480"))
        self.assertEqual(req.estimated_total, Decimal("9600"))

    def test_validation(self):
        r = self.client.post(reverse("branding:apply"), self.data(cartons="3"))
        self.assertContains(r, "minimum order for 500 ml bottle is 10 cartons")

        r = self.client.post(reverse("branding:apply"), self.data(label_text=""))
        self.assertContains(r, "Please upload your logo / label")

        bad = SimpleUploadedFile("evil.svg", b"<svg onload=alert(1)>", content_type="image/svg+xml")
        r = self.client.post(reverse("branding:apply"), self.data(label_file=bad))
        self.assertContains(r, "Please upload a JPG, PNG")

        past = (timezone.localdate() - timedelta(days=1)).isoformat()
        r = self.client.post(reverse("branding:apply"), self.data(needed_by=past))
        self.assertContains(r, "choose a date in the future")

        r = self.client.post(reverse("branding:apply"), self.data(phone="12"))
        self.assertContains(r, "valid phone number")

        self.assertFalse(BrandingRequest.objects.exists())

    def test_honeypot(self):
        self.client.post(reverse("branding:apply"), self.data(website="spam"))
        self.assertFalse(BrandingRequest.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_throttle(self):
        for _ in range(3):
            self.client.post(reverse("branding:apply"), self.data())
        r = self.client.post(reverse("branding:apply"), self.data(), follow=True)
        self.assertContains(r, "several requests")
        self.assertEqual(BrandingRequest.objects.count(), 3)


class ErpTests(BrandingTestCase):

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user("admin", password="pw", role="SUPER_ADMIN")
        self.staff = User.objects.create_user("staff", password="pw", role="COMPANY_STAFF")
        self.dealer = User.objects.create_user("dealer", password="pw", role="DEALER_ADMIN")
        self.client.post(reverse("branding:apply"), self.data())
        self.req = BrandingRequest.objects.get()
        mail.outbox.clear()

    def test_permissions(self):
        detail = reverse("branding:request_detail", args=[self.req.pk])

        self.client.login(username="dealer", password="pw")
        self.assertEqual(self.client.get(reverse("branding:request_list")).status_code, 403)

        self.client.login(username="staff", password="pw")
        self.assertEqual(self.client.get(detail).status_code, 403)

        perm = ModulePermission.objects.create(user=self.staff, module="SALES", can_view=True)
        self.assertContains(self.client.get(detail), "Himalayan Kitchen")
        self.assertEqual(self.client.post(detail, {"status": "QUOTED", "final_price": "9000"}).status_code, 403)
        # staff can never change prices
        self.assertEqual(self.client.get(reverse("branding:option_list")).status_code, 403)

        perm.can_edit = True
        perm.save()
        self.client.post(detail, {"status": "QUOTED", "final_price": "9000"})
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "QUOTED")

    def test_quote_requires_price_and_emails_customer(self):
        self.client.login(username="admin", password="pw")
        detail = reverse("branding:request_detail", args=[self.req.pk])

        r = self.client.post(detail, {"status": "QUOTED", "final_price": ""})
        self.assertContains(r, "Enter the final price")

        r = self.client.post(detail, {"status": "QUOTED", "final_price": "9000", "notify_customer": "on"}, follow=True)
        self.assertContains(r, "customer was emailed")
        self.req.refresh_from_db()
        self.assertEqual(self.req.final_price, Decimal("9000"))
        self.assertEqual(self.req.updated_by, self.admin)
        self.assertEqual(mail.outbox[0].to, ["sita@example.com"])
        self.assertIn("Rs. 9,000.00", mail.outbox[0].body)

    def test_sidebar_badge_and_list(self):
        self.client.login(username="admin", password="pw")
        r = self.client.get(reverse("branding:request_list"))
        self.assertContains(r, self.req.reference)
        self.assertContains(r, 'Branding Requests\n            <span class="badge bg-danger ms-1">1</span>')

    def test_admin_manages_prices(self):
        self.client.login(username="admin", password="pw")

        r = self.client.post(reverse("branding:option_add"), {
            "name": "20 liter jar", "pieces_per_carton": "1", "pricing_unit": "PER_PIECE",
            "price": "250", "minimum_cartons": "2", "display_order": "3", "is_active": "on",
        })
        self.assertRedirects(r, reverse("branding:option_list"))
        jar = BrandingOption.objects.get(name="20 liter jar")
        self.assertEqual(jar.carton_price, Decimal("250"))

        self.client.post(reverse("branding:option_edit", args=[jar.pk]), {
            "name": "20 liter jar", "pieces_per_carton": "1", "pricing_unit": "PER_CARTON",
            "price": "275", "minimum_cartons": "2", "display_order": "3", "is_active": "on",
        })
        jar.refresh_from_db()
        self.assertEqual((jar.pricing_unit, jar.price), ("PER_CARTON", Decimal("275")))

        self.client.post(reverse("branding:option_toggle", args=[jar.pk]))
        jar.refresh_from_db()
        self.assertFalse(jar.is_active)
