from datetime import date
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from dealer_portal.models import (
    DealerCustomer, DealerCustomerLedger, DealerSale, DealerSponsor, DealerVehicle,
    VehicleDispatch, VehicleDispatchSale,
)
from dealers.models import Dealer, DealerProfile
from inventory.models import DealerStock, Dispatch, DispatchItem, Product


TODAY = date.today()


class DealerSummaryTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user('boss', password='pw', role='SUPER_ADMIN')
        self.dealer_user = User.objects.create_user('ktm', password='pw', role='DEALER_ADMIN')
        self.dealer = Dealer.objects.create(name='Ktm', address='x', phone='1')
        DealerProfile.objects.create(dealer=self.dealer, admin_user=self.dealer_user)
        self.water = Product.objects.create(name='Water', unit='PCS')

        # Company charged 15 per unit; dealer received 20 (charge 300).
        dispatch = Dispatch.objects.create(dealer=self.dealer, dispatch_no='D1', dispatch_date=TODAY,
                                           status='APPROVED', charged_amount=300)
        DispatchItem.objects.create(dispatch=dispatch, product=self.water, dispatched_qty=20,
                                    received_qty=20, rate=15, amount=300)
        DealerStock.objects.create(dealer=self.dealer, product=self.water, quantity=10)

        self.customer = DealerCustomer.objects.create(dealer=self.dealer, name='Shop')
        DealerSale.objects.create(dealer=self.dealer, customer=self.customer, invoice_no='C1',
                                  sale_date=TODAY, total_amount=250, paid_amount=50, due_amount=200)
        DealerCustomerLedger.objects.create(customer=self.customer, entry_type='SALE',
                                            debit=250, balance=250)
        DealerCustomerLedger.objects.create(customer=self.customer, entry_type='PAYMENT',
                                            credit=50, balance=200)

        vehicle = DealerVehicle.objects.create(dealer=self.dealer, vehicle_no='V1', driver_name='A')
        vd = VehicleDispatch.objects.create(dealer=self.dealer, vehicle=vehicle, dispatch_no='VD-1',
                                            dispatch_date=TODAY)
        for mode, amount in (('CASH', 100), ('FONEPAY', 40), ('CREDIT', 60)):
            VehicleDispatchSale.objects.create(dispatch=vd, customer=self.customer, product=self.water,
                                               quantity=1, rate=amount, amount=amount, payment_mode=mode)

    def test_dashboard_summary_has_real_figures(self):
        self.client.login(username='boss', password='pw')
        r = self.client.get(reverse('super_dashboard'))
        row = r.context['dealer_summary'][0]
        self.assertEqual(row['counter_sales'], 250)
        self.assertEqual(row['vehicle_sales'], 200)
        self.assertEqual(row['vehicle_cash'], 100)
        self.assertEqual(row['total_sales'], 450)
        self.assertEqual(row['outstanding'], 300)
        self.assertEqual(row['stock_value'], 150)   # 10 left x 15
        self.assertEqual(row['customer_due'], 200)

    def test_dealer_view_page(self):
        self.client.login(username='boss', password='pw')
        r = self.client.get(reverse('super_dealer_dashboard', args=[self.dealer.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['f']['total_sales'], 450)
        self.assertContains(r, 'Open dealer portal')
        self.assertContains(r, 'Shop')

    def test_super_admin_opens_dealer_portal_read_only(self):
        self.client.login(username='boss', password='pw')

        # Not opened yet: the portal is closed to the company.
        self.assertEqual(self.client.get(reverse('dealer_sale_list')).status_code, 403)

        self.client.post(reverse('super_dealer_open_portal', args=[self.dealer.pk]))

        for name in ['dealer_dashboard', 'dealer_sale_list', 'dealer_customer_list',
                     'company_ledger', 'vehicle_dispatch_list', 'dealer_staff_list',
                     'dealer_overall_report', 'sponsor_list', 'dealer_expense_list']:
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 200, name)
        self.assertContains(self.client.get(reverse('dealer_sale_list')), 'Read-only')
        self.assertContains(self.client.get(reverse('dealer_customer_ledger_detail',
                                                    args=[self.customer.pk])), 'Shop')

        # Nothing can be changed.
        self.assertEqual(self.client.get(reverse('dealer_sale_create')).status_code, 403)
        r = self.client.post(reverse('sponsor_create'), {
            'product': self.water.pk, 'quantity': '1', 'sponsor_date': TODAY,
        })
        self.assertEqual(r.status_code, 403)
        self.assertFalse(DealerSponsor.objects.exists())
        r = self.client.post(reverse('dealer_staff_create'), {'username': 'x', 'password': 'Strong-pass-1'})
        self.assertEqual(r.status_code, 403)

        # Leaving returns to the dealer page and closes the portal again.
        r = self.client.post(reverse('super_dealer_exit_portal'))
        self.assertRedirects(r, reverse('super_dealer_dashboard', args=[self.dealer.pk]))
        self.assertEqual(self.client.get(reverse('dealer_sale_list')).status_code, 403)

    def test_dealer_cannot_see_company_side(self):
        self.client.login(username='ktm', password='pw')
        for name, args in [('super_dashboard', []), ('super_dealer_dashboard', [self.dealer.pk]),
                           ('dispatch_list', []), ('dealer_ledger', [self.dealer.pk]),
                           ('stock_ledger', []), ('purchase_list', [])]:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 403, name)
        r = self.client.post(reverse('super_dealer_open_portal', args=[self.dealer.pk]))
        self.assertEqual(r.status_code, 403)

    def test_company_staff_cannot_open_dealer_portal(self):
        User.objects.create_user('staff', password='pw', role='COMPANY_STAFF')
        self.client.login(username='staff', password='pw')
        r = self.client.post(reverse('super_dealer_open_portal', args=[self.dealer.pk]))
        self.assertEqual(r.status_code, 403)


class DealerOwnDashboardTests(DealerSummaryTests):
    """The dealer's own dashboard: today's figures and the sales overview."""

    def login_dealer(self):
        self.client.login(username='ktm', password='pw')

    def today(self):
        return self.client.get(reverse('dealer_dashboard')).context['t']

    def test_credit_not_counted_as_sales(self):
        # setUp: counter invoice 250 with 50 paid, vehicle cash 100 /
        # Fonepay 40 / credit 60. Only money received counts.
        self.login_dealer()
        r = self.client.get(reverse('dealer_dashboard'))
        self.assertEqual(r.status_code, 200)
        t = r.context['t']
        self.assertEqual(t['counter'], 50)
        self.assertEqual(t['counter_credit'], 200)
        self.assertEqual(t['vehicle'], 140)
        self.assertEqual(t['vehicle_fonepay'], 40)
        self.assertEqual(t['vehicle_credit'], 60)
        self.assertEqual(t['dues'], 0)
        self.assertEqual(t['sales'], 190)
        self.assertEqual(t['total'], 190)
        # Credit: counter 200 unpaid + vehicle credit 60, kept in ledger.
        self.assertEqual(t['credit_given'], 260)

    def test_credit_sale_paid_same_day_counts_once(self):
        """Sold 5000 on credit, customer pays 3 hours later the same day:
        today's sales go up by 5000 once, not 10000."""
        from dealer_portal.models import DealerCustomerPayment

        self.login_dealer()
        before = self.today()['sales']

        DealerSale.objects.create(dealer=self.dealer, customer=self.customer, invoice_no='C2',
                                  sale_date=TODAY, total_amount=5000, paid_amount=0,
                                  due_amount=5000)
        self.assertEqual(self.today()['sales'], before)
        self.assertEqual(self.today()['credit_given'], 260 + 5000)

        DealerCustomerPayment.objects.create(dealer=self.dealer, customer=self.customer,
                                             amount=5000, payment_date=TODAY)
        t = self.today()
        self.assertEqual(t['sales'], before + 5000)
        self.assertEqual(t['dues'], 5000)

    def test_vehicle_credit_counts_when_paid(self):
        from dealer_portal.models import DealerCustomerPayment

        self.login_dealer()
        before = self.today()['sales']
        # The 60 vehicle credit is paid today.
        DealerCustomerPayment.objects.create(dealer=self.dealer, customer=self.customer,
                                             amount=60, payment_date=TODAY)
        self.assertEqual(self.today()['sales'], before + 60)

    def test_overview_ranges(self):
        self.login_dealer()
        for choice in ('week', 'month', 'year'):
            r = self.client.get(reverse('dealer_dashboard') + f'?range={choice}')
            self.assertEqual(r.status_code, 200, choice)
            self.assertEqual(r.context['range_totals']['sales'], 190, choice)
            self.assertEqual(r.context['range_totals']['total'], 190, choice)
            if choice != 'year':
                self.assertEqual(r.context['series'][-1]['total'], 190, choice)

    def test_only_refunded_part_of_return_reduces_counter(self):
        from dealer_portal.models import DealerSalesReturn
        sale = DealerSale.objects.get()
        # A return of 30 on a sale with 200 still due only lowers the due:
        # no cash went back, so counter sales stay 50.
        DealerSalesReturn.objects.create(dealer=self.dealer, sale=sale, return_no='R1',
                                         return_date=TODAY, total_return_amount=30,
                                         refund_amount=0)
        self.login_dealer()
        t = self.today()
        self.assertEqual(t['counter'], 50)
        self.assertEqual(t['counter_returns'], 30)

        DealerSalesReturn.objects.create(dealer=self.dealer, sale=sale, return_no='R2',
                                         return_date=TODAY, total_return_amount=20,
                                         refund_amount=20)
        self.assertEqual(self.today()['counter'], 30)
