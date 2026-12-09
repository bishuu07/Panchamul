"""End-to-end walk through the whole business flow, using the real pages
(forms, views and templates) the way a user would, and checking stock,
ledgers and balances after every step."""

import json
from datetime import date
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyNotification, User
from dealer_portal.models import (
    DealerCustomer, DealerCustomerLedger, DealerSponsor, DealerVehicle,
    VehicleDispatch, VehicleTrip,
)
from dealers.ledger import dealer_balance
from dealers.models import Dealer, DealerPayment, DealerStaff
from inventory.models import DealerStock, Dispatch, Product, RawMaterial, Supplier
from inventory.payables import supplier_balance
from sales.models import Customer, CustomerLedger


TODAY = date.today()


class FullFlowTest(TestCase):

    # ---------------------------------------------------------------
    # helpers
    # ---------------------------------------------------------------

    def login(self, username, password='pw'):
        self.client.logout()
        self.assertTrue(self.client.login(username=username, password=password), username)

    def post(self, name, data, args=None, expect=302):
        r = self.client.post(reverse(name, args=args or []), data)
        if r.status_code != expect:
            body = r.content.decode(errors='ignore')
            errors = [line.strip() for line in body.splitlines()
                      if 'alert-danger' in line or 'error' in line.lower()][:8]
            self.fail(f'POST {name} -> {r.status_code}, expected {expect}. {errors}')
        return r

    def get_ok(self, name, args=None, query=''):
        r = self.client.get(reverse(name, args=args or []) + query)
        self.assertEqual(r.status_code, 200, f'GET {name}')
        return r

    def stock(self, obj):
        obj.refresh_from_db()
        return obj.current_stock

    def dealer_qty(self, product):
        row = DealerStock.objects.filter(dealer=self.dealer, product=product).first()
        return row.quantity if row else D('0')

    def ledger_balance(self, customer):
        row = DealerCustomerLedger.objects.filter(customer=customer).order_by('-id').first()
        return row.balance if row else D('0')

    # ---------------------------------------------------------------
    # the flow
    # ---------------------------------------------------------------

    def test_whole_business_flow(self):

        User.objects.create_user('boss', password='pw', role='SUPER_ADMIN')
        self.login('boss')

        # 1. Super admin creates a staff member and gives limited rights.
        self.post('staff_create', {
            'first_name': 'Store', 'last_name': 'Keeper', 'username': 'store',
            'email': '', 'phone': '', 'password': 'pw',
        })
        store = User.objects.get(username='store')
        self.post('permission_edit', {
            'PURCHASE__can_add': 'on', 'PRODUCT__can_view': 'on',
            'PRODUCTION__can_add': 'on',
        }, args=[store.pk])

        # 2. Master data (raw material, product, supplier).
        self.post('raw_material_create', {'name': 'Cap', 'unit': 'PCS', 'minimum_stock': '0', 'is_active': 'on'})
        self.post('product_create', {'name': 'Water 1L', 'unit': 'PCS', 'minimum_stock': '0', 'is_active': 'on'})
        self.post('supplier_create', {'name': 'Cap Supplier', 'phone': '1', 'email': '', 'address': 'x',
                                      'opening_balance': '0', 'is_active': 'on'})
        cap = RawMaterial.objects.get(name='Cap')
        water = Product.objects.get(name='Water 1L')
        supplier = Supplier.objects.get(name='Cap Supplier')

        # 3. Staff only does permitted work.
        self.login('store')
        self.assertEqual(self.client.get(reverse('purchase_create')).status_code, 200)
        self.assertEqual(self.client.get(reverse('dispatch_create')).status_code, 403)
        self.assertEqual(self.client.get(reverse('raw_material_create')).status_code, 403)
        self.assertEqual(self.client.get(reverse('staff_list')).status_code, 403)

        # 4. Staff buys 100 caps @ 2 and pays 50 now.
        self.post('purchase_create', {
            'supplier': supplier.pk, 'invoice_number': 'P-1', 'manage_stock': 'on', 'purchase_date': TODAY,
            'paid_amount': '50', 'payment_method': 'CASH',
            'items_json': json.dumps([{'material': cap.pk, 'quantity': '100', 'rate': '2'}]),
        })
        self.assertEqual(self.stock(cap), 100)
        self.assertEqual(supplier_balance(supplier, TODAY), 150)

        # 5. Admin pays the supplier 100 more -> owes 50.
        self.login('boss')
        self.post('supplier_payment_create', {
            'supplier': supplier.pk, 'payment_date': TODAY, 'amount': '100',
            'payment_method': 'BANK', 'reference_no': '', 'remarks': '',
        })
        self.assertEqual(supplier_balance(supplier, TODAY), 50)
        self.get_ok('supplier_ledger', args=[supplier.pk])
        self.get_ok('supplier_payable_report')

        # 6. Production: issue 60 caps, produce 50 bottles (2 wasted).
        self.post('issue_create', {
            'issue_date': TODAY, 'remarks': '',
            'items_json': json.dumps([{'material': cap.pk, 'quantity': '60'}]),
        })
        self.assertEqual(self.stock(cap), 40)
        self.post('production_create', {
            'batch_number': 'B-1', 'production_date': TODAY, 'remarks': '',
            'items_json': json.dumps([{'product': water.pk, 'quantity_produced': '50', 'quantity_wasted': '2'}]),
        })
        self.assertEqual(self.stock(water), 50)

        # 7. Direct sale to a company customer: 10 @ 20 + 1 bonus, paid 100.
        self.post('customer_create', {'name': 'Hotel', 'phone': '', 'email': '', 'address': '',
                                      'opening_balance': '0', 'is_active': 'on'})
        hotel = Customer.objects.get(name='Hotel')
        self.post('sale_create', {
            'customer': hotel.pk, 'invoice_no': 'INV-1', 'sale_date': TODAY, 'paid_amount': '100',
            'items_json': json.dumps([{'product': water.pk, 'quantity': '10', 'bonus_quantity': '1', 'rate': '20'}]),
        })
        self.assertEqual(self.stock(water), 39)
        hotel_ledger = CustomerLedger.objects.filter(customer=hotel).order_by('-id').first()
        self.assertEqual(hotel_ledger.balance, 100)

        self.post('customer_payment_create', {'customer': hotel.pk, 'payment_date': TODAY,
                                              'amount': '50', 'remarks': ''})
        hotel_ledger = CustomerLedger.objects.filter(customer=hotel).order_by('-id').first()
        self.assertEqual(hotel_ledger.balance, 50)
        self.get_ok('customer_ledger_detail', args=[hotel.pk])

        # 8. Company sponsor, stock adjustment, expense.
        self.post('company_sponsor_create', {'sponsor_date': TODAY, 'product': water.pk,
                                             'quantity': '2', 'recipient': 'Marathon'})
        self.assertEqual(self.stock(water), 37)
        self.post('adjustment_create', {'item': f'PRODUCT:{water.pk}', 'adjustment_date': TODAY,
                                        'counted_qty': '36', 'reason': 'DAMAGE', 'remarks': ''})
        self.assertEqual(self.stock(water), 36)
        self.post('company_expense_create', {'expense_date': TODAY, 'category': 'OFFICE',
                                             'description': 'Paper', 'amount': '500'})

        # 9. Dealer and dealer admin.
        self.post('dealer_create', {'name': 'Ktm Dealer', 'address': 'Ktm', 'phone': '1', 'email': '',
                                    'opening_balance': '0', 'is_active': 'on'})
        self.dealer = Dealer.objects.get(name='Ktm Dealer')
        self.post('dealer_admin_create', {'username': 'ktm', 'first_name': '', 'last_name': '',
                                          'email': '', 'phone': '', 'password': 'pw',
                                          'dealer': self.dealer.pk})

        # 10. Dispatch 30 @ 15 to the dealer.
        self.post('dispatch_create', {
            'dealer': self.dealer.pk, 'dispatch_no': 'DS-1', 'dispatch_date': TODAY, 'remarks': '',
            'items_json': json.dumps([{'product': water.pk, 'quantity': '30', 'rate': '15'}]),
        })
        self.assertEqual(self.stock(water), 6)
        dispatch = Dispatch.objects.get(dispatch_no='DS-1')
        self.assertEqual(dealer_balance(self.dealer, TODAY), 0)  # charged only when received

        # 11. Dealer receives: 26 received, 1 wasted, 1 leakage, 2 returned.
        self.login('ktm')
        item = dispatch.items.get()
        self.post('dealer_dispatch_approval', {
            f'received_{item.pk}': '26', f'wasted_{item.pk}': '1',
            f'leakage_{item.pk}': '1', f'returned_{item.pk}': '2',
            'receipt_remarks': '1 crate broken',
        }, args=[dispatch.pk])
        dispatch.refresh_from_db()
        self.assertEqual(dispatch.status, 'PARTIAL')
        self.assertEqual(dispatch.charged_amount, 390)
        self.assertEqual(self.dealer_qty(water), 26)
        self.assertEqual(self.stock(water), 8)
        self.assertEqual(dealer_balance(self.dealer, TODAY), 390)
        self.assertTrue(CompanyNotification.objects.filter(kind='DISPATCH_RECEIPT').exists())

        # 12. Dealer admin creates a driver login (vehicles + customers).
        self.post('dealer_staff_create', {
            'username': 'driver', 'password': 'Strong-pass-123', 'first_name': 'Hari',
            'designation': 'Driver',
            'VEHICLE__can_add': 'on', 'VEHICLE__can_edit': 'on', 'CUSTOMER__can_add': 'on',
        })
        self.post('dealer_customer_create', {'name': 'Shop A', 'opening_balance': '0', 'is_active': 'on'})
        self.post('dealer_customer_create', {'name': 'Shop B', 'opening_balance': '0', 'is_active': 'on'})
        shop_a = DealerCustomer.objects.get(name='Shop A')
        shop_b = DealerCustomer.objects.get(name='Shop B')

        # 13. Driver runs a vehicle dispatch with two trips.
        self.login('driver', 'Strong-pass-123')
        self.assertEqual(self.client.get(reverse('dealer_sale_create')).status_code, 403)
        self.post('vehicle_create', {'vehicle_no': 'BA 1 KHA 1', 'driver_name': 'Hari', 'phone': '', 'is_active': 'on'})
        vehicle = DealerVehicle.objects.get()
        self.post('vehicle_dispatch_create', {'vehicle': vehicle.pk, 'driver_name': ''})
        vd = VehicleDispatch.objects.get()

        self.post('vehicle_trip_create', {f'qty_{water.pk}': '20'}, args=[vd.pk])
        self.assertEqual(self.dealer_qty(water), 6)
        trip1 = VehicleTrip.objects.get(trip_no=1)
        ti = trip1.items.get()

        # Trip 1: A cash 5 (+1 bonus), A Fonepay 3, B credit 8, 1 sponsor, 2 back.
        self.post('vehicle_trip_close', {
            f'sale_customer_{ti.pk}[]': [shop_a.pk, shop_a.pk, shop_b.pk],
            f'sale_qty_{ti.pk}[]': ['5', '3', '8'],
            f'sale_bonus_{ti.pk}[]': ['1', '0', '0'],
            f'sale_rate_{ti.pk}[]': ['25', '25', '25'],
            f'sale_payment_mode_{ti.pk}[]': ['CASH', 'FONEPAY', 'CREDIT'],
            f'return_{ti.pk}': '2', f'breakage_{ti.pk}': '0',
            f'leakage_{ti.pk}': '0', f'sponsor_{ti.pk}': '1',
            'expense_category[]': ['FUEL'], 'expense_description[]': ['Diesel'],
            'expense_amount[]': ['100'],
        }, args=[trip1.pk])
        trip1.refresh_from_db()
        self.assertTrue(trip1.is_closed)
        self.assertEqual(self.dealer_qty(water), 8)
        # Cash and Fonepay show in A's ledger but leave nothing owing.
        self.assertEqual(self.ledger_balance(shop_a), 0)
        self.assertTrue(DealerCustomerLedger.objects.filter(customer=shop_a, debit=200).exists())
        self.assertEqual(self.ledger_balance(shop_b), 200)
        self.assertTrue(DealerSponsor.objects.filter(source='VEHICLE', quantity=1).exists())
        self.get_ok('vehicle_trip_detail', args=[trip1.pk])

        # Trip 2: load 5, all come back.
        self.post('vehicle_trip_create', {f'qty_{water.pk}': '5'}, args=[vd.pk])
        trip2 = VehicleTrip.objects.get(trip_no=2)
        ti2 = trip2.items.get()
        self.post('vehicle_trip_close', {
            f'return_{ti2.pk}': '5', f'breakage_{ti2.pk}': '0',
            f'leakage_{ti2.pk}': '0', f'sponsor_{ti2.pk}': '0',
        }, args=[trip2.pk])
        self.assertEqual(self.dealer_qty(water), 8)

        self.post('vehicle_dispatch_close', {}, args=[vd.pk])
        vd.refresh_from_db()
        self.assertEqual(vd.status, 'CLOSED')
        self.get_ok('vehicle_dispatch_report', args=[vd.pk])

        # 14. Dealer admin: counter sale, customer payment, sponsor, expense.
        self.login('ktm')
        self.post('dealer_sale_create', {
            'customer': shop_b.pk, 'invoice_no': 'C-1', 'sale_date': TODAY, 'paid_amount': '25',
            'product[]': [water.pk], f'qty_{water.pk}': '3', f'bonus_{water.pk}': '0',
            f'rate_{water.pk}': '25',
        })
        self.assertEqual(self.dealer_qty(water), 5)
        self.assertEqual(self.ledger_balance(shop_b), 250)

        self.post('dealer_customer_payment_create', {'customer': shop_b.pk, 'amount': '100',
                                                     'payment_date': TODAY})
        self.assertEqual(self.ledger_balance(shop_b), 150)

        self.post('sponsor_create', {'customer': shop_a.pk, 'product': water.pk, 'quantity': '1',
                                     'sponsor_date': TODAY, 'remarks': 'Festival'})
        self.assertEqual(self.dealer_qty(water), 4)
        self.post('dealer_expense_create', {'expense_date': TODAY, 'category': 'RENT',
                                            'description': 'Shop rent', 'amount': '1000'})

        # 15. Dealer pays the company 200; company confirms it.
        self.post('company_payment_create', {'payment_date': TODAY, 'amount': '200',
                                             'payment_mode': 'BANK', 'reference_no': 'TX1', 'remarks': ''})
        payment = DealerPayment.objects.get()
        self.assertEqual(payment.status, 'PENDING')
        self.assertEqual(dealer_balance(self.dealer, TODAY), 390)

        self.login('boss')
        self.post('dealer_payment_confirm', {}, args=[payment.pk])
        self.assertEqual(dealer_balance(self.dealer, TODAY), 190)

        # 16. Every report and ledger page opens.
        for name in ['super_dashboard', 'dealer_payment_list', 'company_dealer_outstanding_report',
                     'dispatch_loss_report', 'dealer_sponsor_report', 'company_sponsor_list',
                     'stock_ledger', 'adjustment_list', 'purchase_list', 'sale_list',
                     'customer_outstanding_report', 'notification_list', 'company_expense_report',
                     'dealer_expense_report' if False else 'company_expense_list',
                     'reports:index', 'reports:stock_summary', 'reports:purchases',
                     'reports:production', 'reports:dispatch', 'reports:low_stock',
                     'reports:dealer_stock', 'fiscal:year_list']:
            self.get_ok(name)
        self.get_ok('dealer_ledger', args=[self.dealer.pk])
        self.get_ok('super_dealer_dashboard', args=[self.dealer.pk])

        self.login('ktm')
        for name in ['dealer_dashboard', 'company_ledger', 'dealer_overall_report',
                     'dealer_sales_report', 'dealer_stock_report', 'dealer_outstanding_report',
                     'dealer_customer_ledger_list', 'dealer_expense_report', 'sponsor_list',
                     'vehicle_dispatch_list', 'dealer_dispatch_list', 'dealer_staff_list']:
            self.get_ok(name)
        self.get_ok('dealer_customer_ledger_detail', args=[shop_a.pk])

        self.assertTrue(DealerStaff.objects.filter(user__username='driver', dealer=self.dealer).exists())


class FlowEdgeCaseTests(TestCase):
    """Things a real user can do by accident or on purpose."""

    def setUp(self):
        from dealers.models import DealerProfile

        self.user = User.objects.create_user('ktm', password='pw', role='DEALER_ADMIN')
        self.dealer = Dealer.objects.create(name='D1', address='x', phone='1')
        DealerProfile.objects.create(dealer=self.dealer, admin_user=self.user)
        self.other = Dealer.objects.create(name='D2', address='y', phone='2')
        self.mine = DealerCustomer.objects.create(dealer=self.dealer, name='Mine')
        self.theirs = DealerCustomer.objects.create(dealer=self.other, name='Theirs')
        self.client.login(username='ktm', password='pw')

    def test_cannot_record_payment_for_other_dealers_customer(self):
        r = self.client.post(reverse('dealer_customer_payment_create'), {
            'customer': self.theirs.pk, 'amount': '100', 'payment_date': TODAY,
        })
        self.assertEqual(r.status_code, 404)
        self.assertFalse(DealerCustomerLedger.objects.filter(customer=self.theirs).exists())

    def test_payment_amount_must_be_positive_number(self):
        for amount in ['0', '-5', 'abc']:
            r = self.client.post(reverse('dealer_customer_payment_create'), {
                'customer': self.mine.pk, 'amount': amount, 'payment_date': TODAY,
            })
            self.assertEqual(r.status_code, 200, amount)
        self.assertFalse(DealerCustomerLedger.objects.filter(customer=self.mine).exists())

    def test_cannot_view_other_dealers_customer_ledger(self):
        r = self.client.get(reverse('dealer_customer_ledger_detail', args=[self.theirs.pk]))
        self.assertNotContains(r, 'Theirs')
        self.assertNotContains(r, f'dealer {self.other.pk}')

    def test_double_submit_of_dispatch_receipt_counts_once(self):
        water = Product.objects.create(name='W', unit='PCS')
        dispatch = Dispatch.objects.create(dealer=self.dealer, dispatch_no='X', dispatch_date=TODAY)
        item = dispatch.items.create(product=water, dispatched_qty=10, rate=5, amount=50)
        data = {f'received_{item.pk}': '10', f'wasted_{item.pk}': '0',
                f'leakage_{item.pk}': '0', f'returned_{item.pk}': '0'}
        url = reverse('dealer_dispatch_approval', args=[dispatch.pk])
        self.client.post(url, data)
        self.client.post(url, data)
        self.assertEqual(DealerStock.objects.get(dealer=self.dealer, product=water).quantity, 10)
        self.assertEqual(dealer_balance(self.dealer, TODAY), 50)

    def test_closed_vehicle_dispatch_cannot_get_new_trip(self):
        vehicle = DealerVehicle.objects.create(dealer=self.dealer, vehicle_no='V', driver_name='A')
        vd = VehicleDispatch.objects.create(dealer=self.dealer, vehicle=vehicle, dispatch_no='VD-9',
                                            dispatch_date=TODAY, status='CLOSED')
        r = self.client.post(reverse('vehicle_trip_create', args=[vd.pk]), {})
        self.assertEqual(r.status_code, 404)
