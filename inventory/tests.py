import json
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import ModulePermission, User
from dealer_portal.models import (
    DealerCustomer,
    DealerSale,
    DealerVehicle,
    VehicleDispatch,
    VehicleDispatchSale,
    VehicleTrip,
    VehicleTripItem,
)
from dealers.models import Dealer, DealerProfile

from .models import (
    DealerStock,
    Dispatch,
    DispatchItem,
    MaterialIssue,
    Product,
    RawMaterial,
    RawMaterialPurchase,
    RawMaterialPurchaseItem,
    Supplier,
)
from .stock import InsufficientStock, change_product_stock


class Fixtures(TestCase):

    def setUp(self):

        self.admin = User.objects.create_user(
            'admin', password='pw', role='SUPER_ADMIN'
        )
        self.staff = User.objects.create_user(
            'staff', password='pw', role='COMPANY_STAFF'
        )
        self.dealer_user = User.objects.create_user(
            'dealer', password='pw', role='DEALER_ADMIN'
        )

        self.dealer = Dealer.objects.create(
            name='D1', address='x', phone='1'
        )
        DealerProfile.objects.create(
            dealer=self.dealer, admin_user=self.dealer_user
        )

        self.material = RawMaterial.objects.create(name='Cap', unit='PCS')
        self.p1 = Product.objects.create(
            name='Water 1L', unit='PCS', current_stock=10
        )
        self.p2 = Product.objects.create(
            name='Water 2L', unit='PCS', current_stock=1
        )

    def stock(self, obj):
        obj.refresh_from_db()
        return obj.current_stock

    def dealer_qty(self, product):
        row = DealerStock.objects.filter(
            dealer=self.dealer, product=product
        ).first()
        return row.quantity if row else Decimal('0')


class AccessControlTests(Fixtures):

    def test_anonymous_is_sent_to_login(self):
        r = self.client.get(reverse('raw_material_list'))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r['Location'].startswith('/login/'))

    def test_dealer_cannot_open_company_pages(self):
        self.client.login(username='dealer', password='pw')
        for name in ('raw_material_list', 'supplier_list', 'dispatch_list',
                     'customer_list', 'dealer_list', 'staff_list',
                     'permission_list', 'company_expense_list'):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 403, name
            )

    def test_staff_needs_module_permission(self):
        self.client.login(username='staff', password='pw')
        url = reverse('raw_material_list')
        self.assertEqual(self.client.get(url).status_code, 403)

        ModulePermission.objects.create(
            user=self.staff, module='PRODUCT', can_view=True
        )
        self.assertEqual(self.client.get(url).status_code, 200)
        # view permission does not grant add
        self.assertEqual(
            self.client.get(reverse('raw_material_create')).status_code, 403
        )
        # staff can never manage other staff
        self.assertEqual(
            self.client.get(reverse('staff_list')).status_code, 403
        )

    def test_company_user_gets_403_not_500_on_dealer_portal(self):
        self.client.login(username='admin', password='pw')
        self.assertEqual(
            self.client.get(reverse('dealer_home')).status_code, 403
        )

    def test_delete_requires_post(self):
        self.client.login(username='admin', password='pw')
        url = reverse('raw_material_delete', args=[self.material.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(RawMaterial.objects.filter(pk=self.material.pk).exists())

        self.client.post(url)
        self.assertFalse(RawMaterial.objects.filter(pk=self.material.pk).exists())

    def test_material_with_history_is_deactivated_not_deleted(self):
        supplier = Supplier.objects.create(name='S')
        purchase = RawMaterialPurchase.objects.create(
            supplier=supplier, invoice_number='I1', purchase_date=date.today()
        )
        RawMaterialPurchaseItem.objects.create(
            purchase=purchase, raw_material=self.material,
            quantity=5, rate=1, amount=5
        )
        self.client.login(username='admin', password='pw')
        self.client.post(reverse('raw_material_delete', args=[self.material.pk]))
        self.material.refresh_from_db()
        self.assertFalse(self.material.is_active)
        self.assertEqual(self.material.current_stock, 5)

    def test_login_shows_error_and_redirects_by_role(self):
        r = self.client.post(reverse('login'), {'username': 'admin', 'password': 'bad'})
        self.assertContains(r, 'Invalid username or password.')
        r = self.client.post(reverse('login'), {'username': 'dealer', 'password': 'pw'})
        self.assertRedirects(r, reverse('dealer_dashboard'), fetch_redirect_response=False)


class StockMovementTests(Fixtures):

    def test_purchase_item_create_edit_delete(self):
        supplier = Supplier.objects.create(name='S')
        purchase = RawMaterialPurchase.objects.create(
            supplier=supplier, invoice_number='I1', purchase_date=date.today()
        )
        item = RawMaterialPurchaseItem.objects.create(
            purchase=purchase, raw_material=self.material,
            quantity=10, rate=1, amount=10
        )
        self.assertEqual(self.stock(self.material), 10)

        item.quantity = 7
        item.save()
        self.assertEqual(self.stock(self.material), 7)

        purchase.delete()   # cascades to the item
        self.assertEqual(self.stock(self.material), 0)

    def test_guarded_decrement(self):
        with self.assertRaises(InsufficientStock):
            change_product_stock(self.p2, -5)
        self.assertEqual(self.stock(self.p2), 1)

    def test_issue_more_than_stock_writes_nothing(self):
        self.client.login(username='admin', password='pw')
        r = self.client.post(reverse('issue_create'), {
            'issue_date': '2026-01-01',
            'items_json': json.dumps([{'material': self.material.pk, 'quantity': '3'}]),
        })
        self.assertContains(r, 'Not enough stock')
        self.assertFalse(MaterialIssue.objects.exists())
        self.assertEqual(self.stock(self.material), 0)

    def test_failed_dispatch_rolls_back_earlier_items(self):
        self.client.login(username='admin', password='pw')
        r = self.client.post(reverse('dispatch_create'), {
            'dealer': self.dealer.pk,
            'dispatch_no': 'D-1',
            'dispatch_date': '2026-01-01',
            'items_json': json.dumps([
                {'product': self.p1.pk, 'quantity': 4, 'rate': 10, 'amount': 40},
                {'product': self.p2.pk, 'quantity': 5, 'rate': 10, 'amount': 50},
            ]),
        })
        self.assertContains(r, 'Not enough stock for Water 2L')
        self.assertEqual(self.stock(self.p1), 10)   # previously lost 4
        self.assertFalse(Dispatch.objects.exists())


class DealerPortalTests(Fixtures):

    def setUp(self):
        super().setUp()
        self.client.login(username='dealer', password='pw')

    def make_dispatch(self, qty=4):
        dispatch = Dispatch.objects.create(
            dealer=self.dealer, dispatch_no='D-1',
            dispatch_date=date.today(), total_amount=40
        )
        item = DispatchItem.objects.create(
            dispatch=dispatch, product=self.p1,
            dispatched_qty=qty, rate=10, amount=10 * qty
        )
        return dispatch, item

    def test_approval_page_renders(self):
        dispatch, _ = self.make_dispatch()
        r = self.client.get(reverse('dealer_dispatch_approval', args=[dispatch.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, 'dealer_portal/dispatch_approval.html')

    def test_double_approval_adds_stock_once(self):
        dispatch, item = self.make_dispatch()
        url = reverse('dealer_dispatch_approval', args=[dispatch.pk])
        data = {f'received_{item.pk}': '4', f'damaged_{item.pk}': '0',
                f'returned_{item.pk}': '0'}
        self.client.post(url, data)
        self.client.post(url, data)
        self.assertEqual(self.dealer_qty(self.p1), 4)

    def test_failed_dealer_sale_rolls_back(self):
        DealerStock.objects.create(dealer=self.dealer, product=self.p1, quantity=5)
        DealerStock.objects.create(dealer=self.dealer, product=self.p2, quantity=1)
        customer = DealerCustomer.objects.create(dealer=self.dealer, name='C')

        r = self.client.post(reverse('dealer_sale_create'), {
            'customer': customer.pk,
            'invoice_no': 'S-1',
            'sale_date': '2026-01-01',
            'paid_amount': '0',
            'product[]': [self.p1.pk, self.p2.pk],
            f'qty_{self.p1.pk}': '3', f'rate_{self.p1.pk}': '10',
            f'qty_{self.p2.pk}': '9', f'rate_{self.p2.pk}': '10',
        })
        self.assertContains(r, 'Insufficient stock')
        self.assertEqual(self.dealer_qty(self.p1), 5)   # previously lost 3
        self.assertFalse(DealerSale.objects.exists())

    def test_failed_trip_rolls_back(self):
        DealerStock.objects.create(dealer=self.dealer, product=self.p1, quantity=5)
        DealerStock.objects.create(dealer=self.dealer, product=self.p2, quantity=1)
        vehicle = DealerVehicle.objects.create(
            dealer=self.dealer, vehicle_no='V1', driver_name='X'
        )
        vd = VehicleDispatch.objects.create(
            dealer=self.dealer, vehicle=vehicle, dispatch_no='VD-1',
            dispatch_date=date.today()
        )
        r = self.client.post(reverse('vehicle_trip_create', args=[vd.pk]), {
            f'qty_{self.p1.pk}': '3',
            f'qty_{self.p2.pk}': '9',
        })
        self.assertContains(r, 'Not enough stock')
        self.assertEqual(self.dealer_qty(self.p1), 5)
        self.assertFalse(VehicleTrip.objects.exists())

    def make_trip(self):
        DealerStock.objects.create(dealer=self.dealer, product=self.p1, quantity=0)
        vehicle = DealerVehicle.objects.create(
            dealer=self.dealer, vehicle_no='V1', driver_name='X'
        )
        vd = VehicleDispatch.objects.create(
            dealer=self.dealer, vehicle=vehicle, dispatch_no='VD-1',
            dispatch_date=date.today()
        )
        trip = VehicleTrip.objects.create(dispatch=vd, trip_no=1)
        item = VehicleTripItem.objects.create(trip=trip, product=self.p1, dispatch_qty=3)
        customer = DealerCustomer.objects.create(dealer=self.dealer, name='C')
        return trip, item, customer

    def close_data(self, item, customer, expense_category):
        return {
            f'sale_customer_{item.pk}[]': [customer.pk],
            f'sale_qty_{item.pk}[]': ['2'],
            f'sale_bonus_{item.pk}[]': ['0'],
            f'sale_rate_{item.pk}[]': ['10'],
            f'sale_payment_mode_{item.pk}[]': ['CASH'],
            f'return_{item.pk}': '1',
            'expense_category[]': [expense_category],
            'expense_description[]': ['x'],
            'expense_amount[]': ['5'],
        }

    def test_trip_close_error_after_writes_rolls_back(self):
        trip, item, customer = self.make_trip()
        r = self.client.post(
            reverse('vehicle_trip_close', args=[trip.pk]),
            self.close_data(item, customer, 'BOGUS'),
        )
        self.assertContains(r, 'Invalid expense category.')
        trip.refresh_from_db()
        self.assertFalse(trip.is_closed)
        self.assertFalse(VehicleDispatchSale.objects.exists())
        self.assertEqual(self.dealer_qty(self.p1), 0)   # return not applied

    def test_trip_close_twice_counts_once(self):
        trip, item, customer = self.make_trip()
        url = reverse('vehicle_trip_close', args=[trip.pk])
        self.client.post(url, self.close_data(item, customer, 'FUEL'))
        self.client.post(url, self.close_data(item, customer, 'FUEL'))
        trip.refresh_from_db()
        self.assertTrue(trip.is_closed)
        self.assertEqual(VehicleDispatchSale.objects.count(), 1)
        self.assertEqual(self.dealer_qty(self.p1), 1)


class CompanySalesReturnTests(Fixtures):

    def test_over_return_and_foreign_item_rejected(self):
        from sales.models import Customer, Sale, SaleItem, SalesReturn

        customer = Customer.objects.create(name='C')
        sale = Sale.objects.create(customer=customer, invoice_no='S1', sale_date=date.today())
        other = Sale.objects.create(customer=customer, invoice_no='S2', sale_date=date.today())
        item = SaleItem.objects.create(sale=sale, product=self.p1, quantity=2, rate=10, amount=20)
        foreign = SaleItem.objects.create(sale=other, product=self.p1, quantity=5, rate=10, amount=50)

        self.client.login(username='admin', password='pw')
        url = reverse('sales_return_create')
        base = {'return_no': 'R1', 'sale': sale.pk, 'return_date': '2026-01-01'}

        r = self.client.post(url, {**base, 'items_json': json.dumps([
            {'sale_item': item.pk, 'quantity': 1},
            {'sale_item': item.pk, 'quantity': 5},
        ])})
        self.assertContains(r, 'Return exceeds sold quantity')

        r = self.client.post(url, {**base, 'items_json': json.dumps([
            {'sale_item': foreign.pk, 'quantity': 1},
        ])})
        self.assertContains(r, 'Invalid sale item selected.')

        self.assertFalse(SalesReturn.objects.exists())
        self.assertEqual(self.stock(self.p1), 10)
        item.refresh_from_db()
        self.assertEqual(item.returned_qty, 0)

        r = self.client.post(url, {**base, 'items_json': json.dumps([
            {'sale_item': item.pk, 'quantity': 2},
        ])})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.stock(self.p1), 12)


class SmokeTests(Fixtures):
    """Every page without URL arguments renders for every role (no 500s)."""

    def test_no_server_errors(self):
        from django.urls import NoReverseMatch, get_resolver

        urls = []
        for name in get_resolver().reverse_dict:
            if not isinstance(name, str):
                continue
            try:
                urls.append((name, reverse(name)))
            except NoReverseMatch:
                pass   # needs arguments

        self.assertGreater(len(urls), 40)

        for username in ('admin', 'staff', 'dealer'):
            self.client.login(username=username, password='pw')
            for name, url in urls:
                response = self.client.get(url)
                self.assertLess(
                    response.status_code, 500, f'{username} {name} {url}'
                )


class SupplierPayableTests(Fixtures):

    def setUp(self):
        super().setUp()
        from .models import SupplierPayment
        self.SupplierPayment = SupplierPayment
        self.supplier = Supplier.objects.create(name='Sup', opening_balance=100)
        self.client.login(username='admin', password='pw')

    def post_purchase(self, invoice, qty='10', rate='5', paid='', day='2026-08-01'):
        return self.client.post(reverse('purchase_create'), {
            'supplier': self.supplier.pk,
            'invoice_number': invoice,
            'manage_stock': 'on',
            'purchase_date': day,
            'paid_amount': paid,
            'payment_method': 'CASH',
            'items_json': json.dumps([
                {'material': self.material.pk, 'quantity': qty, 'rate': rate}
            ]),
        })

    def balance(self):
        from .payables import supplier_balance
        return supplier_balance(self.supplier)

    def post_non_stock(self, invoice, rows, paid=''):
        # No 'manage_stock' key: an unticked checkbox is not sent.
        return self.client.post(reverse('purchase_create'), {
            'supplier': self.supplier.pk,
            'invoice_number': invoice,
            'purchase_date': '2026-08-01',
            'paid_amount': paid,
            'payment_method': 'CASH',
            'items_json': json.dumps(rows),
        })

    def test_non_stock_bill_skips_stock_but_counts_in_balance(self):
        from .models import InventoryLedger, RawMaterialPurchaseItem
        r = self.post_non_stock('FOOD-1', [
            {'material': '', 'description': 'Staff lunch', 'quantity': '4', 'rate': '250'},
        ])
        purchase = RawMaterialPurchase.objects.get(invoice_number='FOOD-1')
        self.assertRedirects(r, reverse('purchase_detail', args=[purchase.pk]))
        self.assertFalse(purchase.manage_stock)

        item = RawMaterialPurchaseItem.objects.get(purchase=purchase)
        self.assertIsNone(item.raw_material)
        self.assertEqual(item.item_name, 'Staff lunch')
        self.assertEqual(item.amount, Decimal('1000'))

        self.material.refresh_from_db()
        self.assertEqual(self.material.current_stock, 0)
        self.assertFalse(InventoryLedger.objects.exists())
        self.assertEqual(self.balance(), Decimal('1100'))  # 100 opening + 1000

        detail = self.client.get(reverse('purchase_detail', args=[purchase.pk]))
        self.assertContains(detail, 'Non-stock bill')
        self.assertContains(detail, 'Staff lunch')

        # Deleting it leaves stock alone too.
        self.client.post(reverse('purchase_delete', args=[purchase.pk]))
        self.assertFalse(RawMaterialPurchase.objects.exists())
        self.assertEqual(self.balance(), Decimal('100'))

    def test_non_stock_bill_ignores_material_and_needs_description(self):
        r = self.post_non_stock('FOOD-2', [
            {'material': self.material.pk, 'description': '', 'quantity': '1', 'rate': '50'},
        ])
        self.assertContains(r, 'Enter a description')
        self.assertFalse(RawMaterialPurchase.objects.exists())

    def test_edit_switches_bill_between_stock_and_non_stock(self):
        self.post_purchase('INV-9')  # 10 units into stock
        purchase = RawMaterialPurchase.objects.get(invoice_number='INV-9')
        self.material.refresh_from_db()
        self.assertEqual(self.material.current_stock, 10)

        r = self.client.post(reverse('purchase_edit', args=[purchase.pk]), {
            'supplier': self.supplier.pk,
            'invoice_number': 'INV-9',
            'purchase_date': '2026-08-01',
            'items_json': json.dumps([
                {'description': 'Snacks', 'quantity': '10', 'rate': '5'},
            ]),
        })
        self.assertRedirects(r, reverse('purchase_detail', args=[purchase.pk]))
        purchase.refresh_from_db()
        self.assertFalse(purchase.manage_stock)
        self.material.refresh_from_db()
        self.assertEqual(self.material.current_stock, 0)  # stock taken back out
        self.assertEqual(self.balance(), Decimal('150'))  # amount unchanged

    def test_purchase_report_lists_non_stock_lines(self):
        self.post_purchase('INV-1')
        self.post_non_stock('FOOD-1', [
            {'description': 'Staff lunch', 'quantity': '2', 'rate': '100'},
        ])
        r = self.client.get(reverse('reports:purchases'), {
            'from': '2026-07-16', 'to': '2027-07-15'
        })
        self.assertContains(r, 'Staff lunch')
        self.assertContains(r, 'Non-stock')

    def test_credit_purchase_increases_payable(self):
        self.post_purchase('INV-1')                       # 10 x 5 = 50
        self.assertEqual(self.balance(), Decimal('150'))  # 100 opening + 50
        self.assertFalse(self.SupplierPayment.objects.exists())

    def test_paid_now_creates_linked_payment(self):
        self.post_purchase('INV-1', paid='20')
        payment = self.SupplierPayment.objects.get()
        self.assertEqual(payment.purchase.invoice_number, 'INV-1')
        self.assertEqual(payment.amount, Decimal('20'))
        self.assertEqual(self.balance(), Decimal('130'))

    def test_paid_now_cannot_exceed_total(self):
        r = self.post_purchase('INV-1', paid='60')
        self.assertContains(r, 'cannot be more than')
        self.assertFalse(RawMaterialPurchase.objects.exists())
        self.material.refresh_from_db()
        self.assertEqual(self.material.current_stock, 0)

    def test_payment_reduces_and_delete_restores_balance(self):
        self.post_purchase('INV-1')
        r = self.client.post(reverse('supplier_payment_create'), {
            'supplier': self.supplier.pk,
            'payment_date': '2026-08-05',
            'amount': '120',
            'payment_method': 'BANK',
        })
        self.assertRedirects(r, reverse('supplier_ledger', args=[self.supplier.pk]))
        self.assertEqual(self.balance(), Decimal('30'))

        payment = self.SupplierPayment.objects.get()
        self.client.post(reverse('supplier_payment_delete', args=[payment.pk]))
        self.assertEqual(self.balance(), Decimal('150'))

    def test_payment_against_other_suppliers_invoice_rejected(self):
        other = Supplier.objects.create(name='Other')
        purchase = RawMaterialPurchase.objects.create(
            supplier=other, invoice_number='X', purchase_date=date(2026, 8, 1)
        )
        r = self.client.post(reverse('supplier_payment_create'), {
            'supplier': self.supplier.pk,
            'purchase': purchase.pk,
            'payment_date': '2026-08-05',
            'amount': '10',
            'payment_method': 'CASH',
        })
        self.assertContains(r, 'different supplier')
        self.assertFalse(self.SupplierPayment.objects.exists())

    def test_ledger_running_balance_and_opening(self):
        from .payables import supplier_ledger
        self.post_purchase('INV-1', day='2026-08-01')            # +50
        self.post_purchase('INV-2', qty='2', day='2026-08-10')  # +10
        self.SupplierPayment.objects.create(
            supplier=self.supplier, payment_date=date(2026, 8, 10), amount=40
        )

        opening, rows, totals = supplier_ledger(
            self.supplier, date(2026, 8, 5), date(2026, 8, 31)
        )
        self.assertEqual(opening, Decimal('150'))  # 100 + INV-1
        self.assertEqual([r['type'] for r in rows], ['PURCHASE', 'PAYMENT'])
        self.assertEqual([r['balance'] for r in rows], [Decimal('160'), Decimal('120')])
        self.assertEqual(totals['closing'], Decimal('120'))

    def test_purchase_list_shows_due_without_double_counting(self):
        self.post_purchase('INV-1', paid='20')
        self.SupplierPayment.objects.create(
            supplier=self.supplier,
            purchase=RawMaterialPurchase.objects.get(),
            payment_date=date(2026, 8, 2),
            amount=5,
        )
        from .payables import purchases_with_totals
        p = purchases_with_totals().get()
        self.assertEqual((p.total, p.paid, p.due), (Decimal('50'), Decimal('25'), Decimal('25')))

    def test_supplier_with_payments_is_deactivated_not_deleted(self):
        self.SupplierPayment.objects.create(
            supplier=self.supplier, payment_date=date(2026, 8, 1), amount=10
        )
        self.client.post(reverse('supplier_delete', args=[self.supplier.pk]))
        self.supplier.refresh_from_db()
        self.assertFalse(self.supplier.is_active)

    def test_pages_render(self):
        self.post_purchase('INV-1', paid='10')
        purchase = RawMaterialPurchase.objects.get()
        for url in [
            reverse('supplier_ledger', args=[self.supplier.pk]),
            reverse('supplier_ledger', args=[self.supplier.pk]) + '?export=csv',
            reverse('supplier_payment_list'),
            reverse('supplier_payment_create'),
            reverse('supplier_payment_create') + f'?purchase={purchase.pk}',
            reverse('supplier_payable_report'),
            reverse('supplier_payable_report') + '?due_only=1&export=csv',
            reverse('purchase_list'),
            reverse('purchase_detail', args=[purchase.pk]),
            reverse('supplier_list'),
        ]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_staff_needs_payment_permission(self):
        self.client.login(username='staff', password='pw')
        url = reverse('supplier_payment_create')
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(reverse('supplier_payable_report')).status_code, 403)

        ModulePermission.objects.create(user=self.staff, module='PAYMENT', can_add=True)
        self.assertEqual(self.client.get(url).status_code, 200)


class DispatchReceiptTests(Fixtures):

    def setUp(self):
        super().setUp()
        from accounts.models import CompanyNotification
        self.Notification = CompanyNotification
        # p1 starts at 10 in company stock; dispatch takes 10 out.
        self.dispatch = Dispatch.objects.create(
            dealer=self.dealer, dispatch_no='D-9',
            dispatch_date=date.today(), total_amount=100,
        )
        self.item = DispatchItem.objects.create(
            dispatch=self.dispatch, product=self.p1,
            dispatched_qty=10, rate=10, amount=100,
        )
        self.client.login(username='dealer', password='pw')

    def post(self, view, received, wasted=0, leakage=0, returned=0, remarks=''):
        i = self.item.pk
        return self.client.post(reverse(view, args=[self.dispatch.pk]), {
            f'received_{i}': str(received), f'wasted_{i}': str(wasted),
            f'leakage_{i}': str(leakage), f'returned_{i}': str(returned),
            'receipt_remarks': remarks,
        })

    def approve(self, *args, **kwargs):
        return self.post('dealer_dispatch_approval', *args, **kwargs)

    def test_full_receipt(self):
        self.approve(10)
        self.dispatch.refresh_from_db()
        self.assertEqual(self.dispatch.status, 'APPROVED')
        self.assertEqual(self.dispatch.charged_amount, Decimal('100'))
        self.assertEqual(self.dealer_qty(self.p1), 10)
        n = self.Notification.objects.get()
        self.assertEqual(n.kind, 'DISPATCH_RECEIPT')
        self.assertFalse(n.needs_attention)

    def test_loss_and_return(self):
        self.approve(6, wasted=1, leakage=1, returned=2, remarks='Torn cartons')
        self.dispatch.refresh_from_db()
        self.item.refresh_from_db()

        # Dealer charged only for the 6 received.
        self.assertEqual(self.dispatch.status, 'PARTIAL')
        self.assertEqual(self.dispatch.charged_amount, Decimal('60'))
        self.assertEqual(self.dispatch.receipt_remarks, 'Torn cartons')
        self.assertEqual(
            (self.item.received_qty, self.item.damaged_qty,
             self.item.leakage_qty, self.item.returned_qty),
            (6, 1, 1, 2),
        )
        self.assertEqual(self.dealer_qty(self.p1), 6)
        # Returned goods go back to company stock (10 + 2).
        self.assertEqual(self.stock(self.p1), 12)

        from dealers.ledger import dealer_balance
        self.assertEqual(dealer_balance(self.dealer), Decimal('60'))

        n = self.Notification.objects.get()
        self.assertTrue(n.needs_attention)
        self.assertIn('leakage 1', n.message)
        self.assertIn('Torn cartons', n.message)

    def test_quantities_must_add_up(self):
        r = self.approve(6, wasted=1)
        self.assertContains(r, 'received + wasted + leakage + returned = 7')
        self.dispatch.refresh_from_db()
        self.assertEqual(self.dispatch.status, 'PENDING')
        self.assertEqual(self.dealer_qty(self.p1), 0)
        self.assertFalse(self.Notification.objects.exists())

    def test_edit_applies_only_the_difference(self):
        self.approve(10)
        self.post('dealer_dispatch_edit', 7, leakage=1, returned=2)
        self.dispatch.refresh_from_db()
        self.assertEqual(self.dealer_qty(self.p1), 7)
        self.assertEqual(self.stock(self.p1), 12)
        self.assertEqual(self.dispatch.charged_amount, Decimal('70'))
        self.assertEqual(self.dispatch.status, 'PARTIAL')

        # Change returned 2 -> 0, received 7 -> 9.
        self.post('dealer_dispatch_edit', 9, leakage=1, returned=0)
        self.dispatch.refresh_from_db()
        self.assertEqual(self.dealer_qty(self.p1), 9)
        self.assertEqual(self.stock(self.p1), 10)
        self.assertEqual(self.dispatch.charged_amount, Decimal('90'))

        edits = self.Notification.objects.filter(kind='DISPATCH_EDIT')
        self.assertEqual(edits.count(), 2)
        self.assertIn('returned 2 -> 0', edits.first().message)

    def test_edit_without_changes_does_not_notify(self):
        self.approve(10)
        self.post('dealer_dispatch_edit', 10)
        self.assertEqual(self.Notification.objects.count(), 1)

    def test_edit_cannot_take_back_sold_stock(self):
        self.approve(10)
        from inventory.stock import change_dealer_stock
        change_dealer_stock(self.dealer, self.p1, -8)  # dealer sold 8
        r = self.post('dealer_dispatch_edit', 1, wasted=9)
        self.assertEqual(r.status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.received_qty, 10)
        self.assertEqual(self.dealer_qty(self.p1), 2)

    def test_company_pages_and_notifications(self):
        self.approve(6, wasted=1, leakage=1, returned=2)
        self.client.login(username='admin', password='pw')

        detail = self.client.get(reverse('dispatch_detail', args=[self.dispatch.pk]))
        self.assertContains(detail, 'Received with loss/returns')

        report = self.client.get(reverse('dispatch_loss_report'))
        self.assertEqual(report.context['totals']['loss_value'], Decimal('20'))
        self.assertEqual(
            self.client.get(reverse('dispatch_loss_report') + '?export=csv').status_code, 200
        )

        page = self.client.get(reverse('notification_list'))
        self.assertContains(page, 'D-9')
        self.assertEqual(page.context['unread_notifications'], 1)

        n = self.Notification.objects.get()
        r = self.client.post(reverse('notification_open', args=[n.pk]))
        self.assertRedirects(r, reverse('dispatch_detail', args=[self.dispatch.pk]),
                             fetch_redirect_response=False)
        n.refresh_from_db()
        self.assertEqual(n.read_by, self.admin)

    def test_staff_sees_only_permitted_notifications(self):
        self.approve(10)
        self.client.login(username='staff', password='pw')
        # (the dealer's flash message also mentions D-9, so match the title)
        title = 'approved dispatch D-9'
        page = self.client.get(reverse('notification_list'))
        self.assertNotContains(page, title)
        self.assertEqual(page.context['unread_notifications'], 0)

        ModulePermission.objects.create(user=self.staff, module='DISPATCH', can_view=True)
        page = self.client.get(reverse('notification_list'))
        self.assertContains(page, title)
        self.assertEqual(page.context['unread_notifications'], 1)

    def test_dealer_cannot_open_company_notifications(self):
        self.approve(10)
        self.assertEqual(self.client.get(reverse('notification_list')).status_code, 403)
