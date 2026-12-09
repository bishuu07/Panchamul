from datetime import date
from decimal import Decimal as D

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from dealers.forms import DealerForm
from dealers.models import Dealer, DealerProfile
from expenses.models import TripExpense
from inventory.models import Product

from .daily_report import build_daily_report
from .models import (
    DailyReportLog, DealerCustomer, DealerCustomerPayment, DealerSale, DealerSaleItem,
    DealerVehicle, VehicleDispatch, VehicleDispatchSale, VehicleTrip, VehicleTripItem,
)


TODAY = date.today()


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class DailyReportTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user('ktm', password='pw', role='DEALER_ADMIN')
        self.dealer = Dealer.objects.create(
            name='Ktm', address='x', phone='1',
            report_emails='owner@example.com\npartner@example.com',
        )
        DealerProfile.objects.create(dealer=self.dealer, admin_user=self.user)
        self.water = Product.objects.create(name='Water', unit='PCS')
        self.juice = Product.objects.create(name='Juice', unit='PCS')
        self.shop = DealerCustomer.objects.create(dealer=self.dealer, name='Shop')
        self.client.login(username='ktm', password='pw')

    def vehicle_day(self, vehicle_no, trips, status='OPEN'):
        """trips: list of {product: (loaded, sold, returned, amount, mode)}"""
        vehicle = DealerVehicle.objects.create(dealer=self.dealer, vehicle_no=vehicle_no, driver_name='Hari')
        vd = VehicleDispatch.objects.create(dealer=self.dealer, vehicle=vehicle,
                                            dispatch_no=f'VD-{vehicle_no}', dispatch_date=TODAY, status=status)
        for n, trip_items in enumerate(trips, start=1):
            trip = VehicleTrip.objects.create(dispatch=vd, trip_no=n, is_closed=True)
            for product, (loaded, sold, returned, amount, mode) in trip_items.items():
                VehicleTripItem.objects.create(trip=trip, product=product, dispatch_qty=loaded,
                                               sold_qty=sold, return_qty=returned, sales_amount=amount)
                VehicleDispatchSale.objects.create(dispatch=vd, customer=self.shop, product=product,
                                                   quantity=sold, rate=amount / sold, amount=amount,
                                                   payment_mode=mode)
        return vd

    def test_report_combines_all_trips_per_item(self):
        self.vehicle_day('V1', [
            {self.water: (20, 15, 5, D('300'), 'CASH')},
            {self.water: (10, 10, 0, D('200'), 'CREDIT'), self.juice: (5, 5, 0, D('250'), 'FONEPAY')},
            {self.water: (8, 6, 2, D('120'), 'CASH')},
        ])
        report = build_daily_report(self.dealer, TODAY)
        v = report['vehicles'][0]
        self.assertEqual(v['trips'], 3)
        water = next(i for i in v['items'] if i['product'] == self.water)
        self.assertEqual((water['loaded'], water['sold'], water['returned'], water['amount']),
                         (38, 31, 7, 620))
        self.assertEqual((v['cash'], v['fonepay'], v['credit']), (420, 250, 200))
        # Credit 200 is not sales until paid: cash 420 + Fonepay 250.
        self.assertEqual(report['summary']['vehicle_sales'], 670)
        self.assertEqual(report['summary']['credit_sales'], 200)

    def test_counter_cash_and_dues_in_summary(self):
        sale = DealerSale.objects.create(dealer=self.dealer, customer=self.shop, invoice_no='C1',
                                         sale_date=TODAY, total_amount=500, paid_amount=300, due_amount=200)
        DealerSaleItem.objects.create(sale=sale, product=self.water, quantity=20, rate=25, amount=500)
        DealerCustomerPayment.objects.create(dealer=self.dealer, customer=self.shop, amount=100, payment_date=TODAY)
        vd = self.vehicle_day('V1', [{self.water: (10, 10, 0, D('250'), 'CASH')}])
        TripExpense.objects.create(trip=vd.trips.first(), expense_date=TODAY, category='FUEL', amount=50)

        s = build_daily_report(self.dealer, TODAY)['summary']
        # Money received: counter paid 300 + vehicle cash 250 + credit
        # collected 100. The 200 counter credit is not counted.
        self.assertEqual(s['total_sales'], 650)
        self.assertEqual(s['counter_sales'], 300)
        self.assertEqual(s['cash_sales'], 550)          # counter paid 300 + vehicle cash 250
        self.assertEqual(s['credit_sales'], 200)
        self.assertEqual(s['dues_collected'], 100)
        self.assertEqual(s['cash_in_hand'], 600)        # 550 + 100 - 50

    def close(self, vd):
        return self.client.post(reverse('vehicle_dispatch_close', args=[vd.pk]))

    def test_email_sent_only_when_last_dispatch_closes(self):
        v1 = self.vehicle_day('V1', [{self.water: (10, 10, 0, D('250'), 'CASH')}])
        v2 = self.vehicle_day('V2', [{self.juice: (4, 4, 0, D('200'), 'CREDIT')}])

        self.close(v1)
        self.assertEqual(len(mail.outbox), 0)   # V2 still out

        self.close(v2)
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ['owner@example.com', 'partner@example.com'])
        self.assertIn('Ktm daily report', email.subject)
        html = email.alternatives[0][0]
        self.assertIn('V1', html)
        self.assertIn('V2', html)
        self.assertIn('Cash sales', html)
        self.assertEqual(DailyReportLog.objects.get().status, 'SENT')

    def test_no_emails_set_is_logged_not_sent(self):
        self.dealer.report_emails = ''
        self.dealer.save()
        vd = self.vehicle_day('V1', [{self.water: (10, 10, 0, D('250'), 'CASH')}])
        r = self.close(vd)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(DailyReportLog.objects.get().status, 'NO_RECIPIENTS')

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
                       EMAIL_HOST='127.0.0.1', EMAIL_PORT=1, EMAIL_TIMEOUT=1)
    def test_email_failure_does_not_stop_closing(self):
        vd = self.vehicle_day('V1', [{self.water: (10, 10, 0, D('250'), 'CASH')}])
        self.close(vd)
        vd.refresh_from_db()
        self.assertEqual(vd.status, 'CLOSED')
        self.assertEqual(DailyReportLog.objects.get().status, 'FAILED')

    def test_daily_report_page_and_manual_send(self):
        self.vehicle_day('V1', [{self.water: (10, 10, 0, D('250'), 'CASH')}])
        r = self.client.get(reverse('dealer_daily_report'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'owner@example.com')
        self.client.post(reverse('dealer_daily_report'), {'date': TODAY.isoformat()})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(DailyReportLog.objects.get().trigger, 'MANUAL')


class ReportEmailFieldTests(TestCase):

    def form(self, emails):
        return DealerForm({'name': 'D', 'address': 'x', 'phone': '1', 'opening_balance': '0',
                           'is_active': 'on', 'report_emails': emails})

    def test_many_separators_and_duplicates(self):
        f = self.form('a@x.com, b@x.com;c@x.com\nA@x.com  d@x.com')
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.cleaned_data['report_emails'], 'a@x.com\nb@x.com\nc@x.com\nd@x.com')

    def test_invalid_email_rejected(self):
        f = self.form('good@x.com, not-an-email')
        self.assertFalse(f.is_valid())
        self.assertIn('not-an-email', str(f.errors))

    def test_optional(self):
        self.assertTrue(self.form('').is_valid())
