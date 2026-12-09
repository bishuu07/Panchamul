"""Tests for sponsor, dealer staff and the edit/delete pages."""

import json
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from dealer_portal.models import DealerCustomer, DealerSale, DealerSponsor, DealerVehicle
from dealers.models import Dealer, DealerProfile, DealerStaff, DealerStaffPermission
from inventory.models import (
    DealerStock,
    Dispatch,
    InventoryLedger,
    Product,
    RawMaterial,
    RawMaterialPurchase,
    StockAdjustment,
    Supplier,
    SupplierPayment,
)
from inventory.stock import change_material_stock

from .models import CompanySponsor, Customer, CustomerLedger, Sale, SaleItem


class Base(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user('admin', password='pw', role='SUPER_ADMIN')
        self.dealer_user = User.objects.create_user('dealer', password='pw', role='DEALER_ADMIN')
        self.dealer = Dealer.objects.create(name='D1', address='x', phone='1')
        DealerProfile.objects.create(dealer=self.dealer, admin_user=self.dealer_user)

        self.other_dealer = Dealer.objects.create(name='D2', address='y', phone='2')

        self.product = Product.objects.create(name='Water', unit='PCS', current_stock=50)
        self.material = RawMaterial.objects.create(name='Cap', unit='PCS')

    def stock(self, obj):
        obj.refresh_from_db()
        return obj.current_stock

    def dealer_qty(self, product, dealer=None):
        row = DealerStock.objects.filter(dealer=dealer or self.dealer, product=product).first()
        return row.quantity if row else Decimal('0')


# ---------------------------------------------------------------------
# Sponsor
# ---------------------------------------------------------------------

class CompanySponsorTests(Base):

    def setUp(self):
        super().setUp()
        self.client.login(username='admin', password='pw')

    def test_create_edit_delete_moves_stock(self):
        r = self.client.post(reverse('company_sponsor_create'), {
            'sponsor_date': date.today(), 'product': self.product.pk,
            'quantity': '5', 'recipient': 'School sports day',
        })
        self.assertRedirects(r, reverse('company_sponsor_list'))
        self.assertEqual(self.stock(self.product), 45)

        sponsor = CompanySponsor.objects.get()
        self.assertTrue(InventoryLedger.objects.filter(txn_type='SPONSOR', qty_out=5).exists())

        self.client.post(reverse('company_sponsor_edit', args=[sponsor.pk]), {
            'sponsor_date': date.today(), 'product': self.product.pk,
            'quantity': '8', 'recipient': 'School sports day',
        })
        self.assertEqual(self.stock(self.product), 42)

        self.client.post(reverse('company_sponsor_delete', args=[sponsor.pk]))
        self.assertEqual(self.stock(self.product), 50)
        self.assertFalse(CompanySponsor.objects.exists())

    def test_not_enough_stock_is_refused(self):
        r = self.client.post(reverse('company_sponsor_create'), {
            'sponsor_date': date.today(), 'product': self.product.pk,
            'quantity': '500', 'recipient': 'Club',
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Not enough stock')
        self.assertEqual(self.stock(self.product), 50)

    def test_needs_customer_or_recipient(self):
        r = self.client.post(reverse('company_sponsor_create'), {
            'sponsor_date': date.today(), 'product': self.product.pk, 'quantity': '1',
        })
        self.assertContains(r, 'Pick a customer')
        self.assertFalse(CompanySponsor.objects.exists())

    def test_dealer_sponsor_report(self):
        DealerSponsor.objects.create(
            dealer=self.dealer, product=self.product, quantity=3,
            sponsor_date=date.today(), source='DEALER', remarks='Festival',
        )
        r = self.client.get(reverse('dealer_sponsor_report'))
        self.assertContains(r, 'Festival')


class DealerSponsorTests(Base):

    def setUp(self):
        super().setUp()
        DealerStock.objects.create(dealer=self.dealer, product=self.product, quantity=10)
        self.customer = DealerCustomer.objects.create(dealer=self.dealer, name='Ram')
        self.client.login(username='dealer', password='pw')

    def test_cannot_pick_another_dealers_customer(self):
        stranger = DealerCustomer.objects.create(dealer=self.other_dealer, name='Other')
        self.client.post(reverse('sponsor_create'), {
            'customer': stranger.pk, 'product': self.product.pk,
            'quantity': '2', 'sponsor_date': date.today(),
        })
        self.assertFalse(DealerSponsor.objects.exists())
        self.assertEqual(self.dealer_qty(self.product), 10)

    def test_edit_and_delete_move_dealer_stock(self):
        self.client.post(reverse('sponsor_create'), {
            'customer': self.customer.pk, 'product': self.product.pk,
            'quantity': '2', 'sponsor_date': date.today(),
        })
        sponsor = DealerSponsor.objects.get()
        self.assertEqual(self.dealer_qty(self.product), 8)

        self.client.post(reverse('sponsor_edit', args=[sponsor.pk]), {
            'customer': self.customer.pk, 'product': self.product.pk,
            'quantity': '5', 'sponsor_date': date.today(),
        })
        self.assertEqual(self.dealer_qty(self.product), 5)

        self.client.post(reverse('sponsor_delete', args=[sponsor.pk]))
        self.assertEqual(self.dealer_qty(self.product), 10)

    def test_trip_sponsor_cannot_be_deleted_from_portal(self):
        sponsor = DealerSponsor.objects.create(
            dealer=self.dealer, product=self.product, quantity=1,
            sponsor_date=date.today(), source='VEHICLE',
        )
        r = self.client.post(reverse('sponsor_delete', args=[sponsor.pk]))
        self.assertEqual(r.status_code, 404)


# ---------------------------------------------------------------------
# Dealer staff
# ---------------------------------------------------------------------

class DealerStaffTests(Base):

    def make_staff(self, perms, dealer=None, username='counter'):
        user = User.objects.create_user(username, password='pw', role='DEALER_STAFF')
        staff = DealerStaff.objects.create(user=user, dealer=dealer or self.dealer)
        for module, flags in perms.items():
            DealerStaffPermission.objects.create(
                staff=staff, module=module,
                **{a: True for a in flags},
            )
        return staff

    def test_admin_creates_staff_with_permissions(self):
        self.client.login(username='dealer', password='pw')
        r = self.client.post(reverse('dealer_staff_create'), {
            'username': 'ram', 'password': 'a-Strong-pass-91',
            'first_name': 'Ram', 'designation': 'Counter',
            'SALES__can_add': 'on',
        })
        self.assertRedirects(r, reverse('dealer_staff_list'))
        staff = DealerStaff.objects.get(user__username='ram')
        self.assertEqual(staff.dealer, self.dealer)
        self.assertEqual(staff.user.role, 'DEALER_STAFF')
        perm = staff.permissions.get(module='SALES')
        self.assertTrue(perm.can_view and perm.can_add)

        self.client.logout()
        self.assertTrue(self.client.login(username='ram', password='a-Strong-pass-91'))
        self.assertEqual(self.client.get(reverse('dealer_sale_create')).status_code, 200)

    def test_staff_only_reaches_permitted_pages(self):
        self.make_staff({'SALES': ['can_view']})
        self.client.login(username='counter', password='pw')

        self.assertEqual(self.client.get(reverse('dealer_sale_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('dealer_sale_create')).status_code, 403)
        self.assertEqual(self.client.get(reverse('company_ledger')).status_code, 403)
        self.assertEqual(self.client.get(reverse('dealer_dashboard')).status_code, 403)
        self.assertEqual(self.client.get(reverse('dealer_staff_list')).status_code, 403)

        # The landing page works and the sidebar hides other areas.
        r = self.client.get(reverse('dealer_staff_dashboard'))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, reverse('company_ledger'))

    def test_staff_works_on_own_dealers_data(self):
        self.make_staff({'CUSTOMER': ['can_add', 'can_edit']})
        self.client.login(username='counter', password='pw')

        self.client.post(reverse('dealer_customer_create'), {
            'name': 'New shop', 'opening_balance': '0', 'is_active': 'on',
        })
        self.assertTrue(DealerCustomer.objects.filter(dealer=self.dealer, name='New shop').exists())

        stranger = DealerCustomer.objects.create(dealer=self.other_dealer, name='Other')
        r = self.client.get(reverse('dealer_customer_edit', args=[stranger.pk]))
        self.assertEqual(r.status_code, 404)

    def test_staff_with_reports_sees_dashboard(self):
        self.make_staff({'REPORT': ['can_view']})
        self.client.login(username='counter', password='pw')
        r = self.client.get(reverse('dealer_staff_dashboard'))
        self.assertRedirects(r, reverse('dealer_dashboard'))

    def test_inactive_dealer_blocks_staff(self):
        self.make_staff({'SALES': ['can_view']})
        self.dealer.is_active = False
        self.dealer.save()
        self.client.login(username='counter', password='pw')
        self.assertEqual(self.client.get(reverse('dealer_sale_list')).status_code, 403)

    def test_admin_cannot_touch_other_dealers_staff(self):
        other = self.make_staff({}, dealer=self.other_dealer, username='x')
        self.client.login(username='dealer', password='pw')
        r = self.client.post(reverse('dealer_staff_delete', args=[other.pk]))
        self.assertEqual(r.status_code, 404)
        self.assertTrue(User.objects.filter(username='x').exists())

    def test_disable_and_delete(self):
        staff = self.make_staff({'SALES': ['can_view']})
        self.client.login(username='dealer', password='pw')
        self.client.post(reverse('dealer_staff_toggle', args=[staff.pk]))
        staff.user.refresh_from_db()
        self.assertFalse(staff.user.is_active)
        self.client.post(reverse('dealer_staff_delete', args=[staff.pk]))
        self.assertFalse(User.objects.filter(username='counter').exists())


# ---------------------------------------------------------------------
# Staff / dealer admin / customer / vehicle edit & delete
# ---------------------------------------------------------------------

class UserCrudTests(Base):

    def setUp(self):
        super().setUp()
        self.client.login(username='admin', password='pw')

    def test_staff_edit_and_delete(self):
        staff = User.objects.create_user('s1', password='pw', role='COMPANY_STAFF')
        self.client.post(reverse('staff_edit', args=[staff.pk]), {
            'username': 's1', 'first_name': 'Sita', 'is_active': 'on',
        })
        staff.refresh_from_db()
        self.assertEqual(staff.first_name, 'Sita')
        self.assertTrue(staff.check_password('pw'))  # empty password keeps it

        self.client.post(reverse('staff_delete', args=[staff.pk]))
        self.assertFalse(User.objects.filter(pk=staff.pk).exists())

    def test_dealer_admin_edit_moves_to_free_dealer(self):
        self.client.post(reverse('dealer_admin_edit', args=[self.dealer_user.pk]), {
            'username': 'dealer', 'dealer': self.other_dealer.pk, 'is_active': 'on',
        })
        self.assertEqual(DealerProfile.objects.get(admin_user=self.dealer_user).dealer, self.other_dealer)

    def test_dealer_admin_delete_keeps_dealer(self):
        self.client.post(reverse('dealer_admin_delete', args=[self.dealer_user.pk]))
        self.assertFalse(User.objects.filter(pk=self.dealer_user.pk).exists())
        self.assertTrue(Dealer.objects.filter(pk=self.dealer.pk).exists())

    def test_create_form_lists_only_dealers_without_admin(self):
        r = self.client.get(reverse('dealer_admin_create'))
        dealers = list(r.context['form'].fields['dealer'].queryset)
        self.assertEqual(dealers, [self.other_dealer])

    def test_customer_with_sales_is_deactivated(self):
        used = Customer.objects.create(name='Used')
        Sale.objects.create(customer=used, invoice_no='S1', sale_date=date.today())
        unused = Customer.objects.create(name='Unused')

        self.client.post(reverse('customer_delete', args=[used.pk]))
        self.client.post(reverse('customer_delete', args=[unused.pk]))

        used.refresh_from_db()
        self.assertFalse(used.is_active)
        self.assertFalse(Customer.objects.filter(pk=unused.pk).exists())

    def test_dealer_vehicle_edit_and_delete(self):
        vehicle = DealerVehicle.objects.create(dealer=self.dealer, vehicle_no='V1', driver_name='A')
        self.client.logout()
        self.client.login(username='dealer', password='pw')
        self.client.post(reverse('vehicle_edit', args=[vehicle.pk]), {
            'vehicle_no': 'V1', 'driver_name': 'B', 'phone': '', 'is_active': 'on',
        })
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.driver_name, 'B')
        self.client.post(reverse('vehicle_delete', args=[vehicle.pk]))
        self.assertFalse(DealerVehicle.objects.filter(pk=vehicle.pk).exists())


# ---------------------------------------------------------------------
# Adjustments, purchases, dispatches, sales
# ---------------------------------------------------------------------

class DocumentCrudTests(Base):

    def setUp(self):
        super().setUp()
        self.client.login(username='admin', password='pw')
        self.supplier = Supplier.objects.create(name='S')

    # -- adjustments
    def test_adjustment_edit_and_delete(self):
        self.client.post(reverse('adjustment_create'), {
            'item': f'PRODUCT:{self.product.pk}', 'adjustment_date': date.today(),
            'counted_qty': '45', 'reason': 'COUNT',
        })
        adj = StockAdjustment.objects.get()
        self.assertEqual(self.stock(self.product), 45)

        self.client.post(reverse('adjustment_edit', args=[adj.pk]), {
            'adjustment_date': date.today(), 'counted_qty': '47', 'reason': 'COUNT',
        })
        adj.refresh_from_db()
        self.assertEqual(adj.difference, -3)
        self.assertEqual(self.stock(self.product), 47)

        self.client.post(reverse('adjustment_delete', args=[adj.pk]))
        self.assertEqual(self.stock(self.product), 50)
        self.assertFalse(StockAdjustment.objects.exists())

    # -- purchases
    def make_purchase(self, qty='10', rate='2'):
        self.client.post(reverse('purchase_create'), {
            'supplier': self.supplier.pk, 'invoice_number': 'P-1', 'manage_stock': 'on',
            'purchase_date': date.today(), 'paid_amount': '0',
            'items_json': json.dumps([{'material': self.material.pk, 'quantity': qty, 'rate': rate}]),
        })
        return RawMaterialPurchase.objects.get(invoice_number='P-1')

    def test_purchase_edit_changes_stock(self):
        purchase = self.make_purchase()
        self.assertEqual(self.stock(self.material), 10)

        r = self.client.post(reverse('purchase_edit', args=[purchase.pk]), {
            'supplier': self.supplier.pk, 'invoice_number': 'P-1', 'manage_stock': 'on',
            'purchase_date': date.today(),
            'items_json': json.dumps([{'material': self.material.pk, 'quantity': '6', 'rate': '3'}]),
        })
        self.assertRedirects(r, reverse('purchase_detail', args=[purchase.pk]))
        self.assertEqual(self.stock(self.material), 6)
        self.assertEqual(purchase.items.get().amount, 18)

    def test_purchase_edit_refuses_if_material_already_used(self):
        purchase = self.make_purchase()
        change_material_stock(self.material, -8, entry={'date': date.today()})

        r = self.client.post(reverse('purchase_edit', args=[purchase.pk]), {
            'supplier': self.supplier.pk, 'invoice_number': 'P-1', 'manage_stock': 'on',
            'purchase_date': date.today(),
            'items_json': json.dumps([{'material': self.material.pk, 'quantity': '5', 'rate': '2'}]),
        })
        self.assertContains(r, 'negative')
        self.assertEqual(self.stock(self.material), 2)
        self.assertEqual(purchase.items.get().quantity, 10)

    def test_purchase_delete(self):
        purchase = self.make_purchase()
        SupplierPayment.objects.create(
            supplier=self.supplier, purchase=purchase, payment_date=date.today(), amount=5
        )
        self.client.post(reverse('purchase_delete', args=[purchase.pk]))
        self.assertTrue(RawMaterialPurchase.objects.filter(pk=purchase.pk).exists())

        SupplierPayment.objects.all().delete()
        self.client.post(reverse('purchase_delete', args=[purchase.pk]))
        self.assertFalse(RawMaterialPurchase.objects.filter(pk=purchase.pk).exists())
        self.assertEqual(self.stock(self.material), 0)

    # -- dispatches
    def make_dispatch(self, qty='5'):
        self.client.post(reverse('dispatch_create'), {
            'dealer': self.dealer.pk, 'dispatch_no': 'DS-1',
            'dispatch_date': date.today(),
            'items_json': json.dumps([{'product': self.product.pk, 'quantity': qty, 'rate': '10'}]),
        })
        return Dispatch.objects.get(dispatch_no='DS-1')

    def test_dispatch_edit_and_delete_while_pending(self):
        dispatch = self.make_dispatch()
        self.assertEqual(self.stock(self.product), 45)
        self.assertEqual(dispatch.total_amount, 50)

        self.client.post(reverse('dispatch_edit', args=[dispatch.pk]), {
            'dealer': self.dealer.pk, 'dispatch_no': 'DS-1',
            'dispatch_date': date.today(),
            'items_json': json.dumps([{'product': self.product.pk, 'quantity': '7', 'rate': '10'}]),
        })
        dispatch.refresh_from_db()
        self.assertEqual(self.stock(self.product), 43)
        self.assertEqual(dispatch.total_amount, 70)

        self.client.post(reverse('dispatch_delete', args=[dispatch.pk]))
        self.assertFalse(Dispatch.objects.filter(pk=dispatch.pk).exists())
        self.assertEqual(self.stock(self.product), 50)

    def test_received_dispatch_cannot_change(self):
        dispatch = self.make_dispatch()
        Dispatch.objects.filter(pk=dispatch.pk).update(status='APPROVED')

        self.client.post(reverse('dispatch_delete', args=[dispatch.pk]))
        self.assertTrue(Dispatch.objects.filter(pk=dispatch.pk).exists())
        r = self.client.get(reverse('dispatch_edit', args=[dispatch.pk]))
        self.assertRedirects(r, reverse('dispatch_detail', args=[dispatch.pk]))

    # -- sales
    def make_sale(self, paid='30'):
        customer = Customer.objects.create(name='C')
        sale = Sale.objects.create(
            customer=customer, invoice_no='INV-1', sale_date=date.today(),
            total_amount=100, paid_amount=Decimal(paid),
        )
        SaleItem.objects.create(sale=sale, product=self.product, quantity=10,
                                bonus_quantity=1, rate=10, amount=100)
        Product.objects.filter(pk=self.product.pk).update(current_stock=39)
        CustomerLedger.objects.create(customer=customer, entry_type='SALE', debit=100,
                                      balance=100, reference='INV-1', remarks='Company Sale')
        CustomerLedger.objects.create(customer=customer, entry_type='PAYMENT', credit=Decimal(paid),
                                      balance=100 - Decimal(paid), reference='INV-1',
                                      remarks='Company Sale Payment')
        CustomerLedger.objects.create(customer=customer, entry_type='PAYMENT', credit=10,
                                      balance=60, reference='Cash', remarks='Payment')
        return sale, customer

    def test_sale_edit_updates_ledger(self):
        sale, customer = self.make_sale()
        self.client.post(reverse('sale_edit', args=[sale.pk]), {
            'invoice_no': 'INV-1A', 'sale_date': date.today(), 'paid_amount': '50',
        })
        sale.refresh_from_db()
        self.assertEqual(sale.status, 'PARTIAL')
        self.assertEqual(sale.due_amount, 50)
        last = CustomerLedger.objects.filter(customer=customer).order_by('-id').first()
        self.assertEqual(last.balance, 40)
        self.assertEqual(CustomerLedger.objects.filter(reference='INV-1A').count(), 2)

    def test_sale_paid_cannot_exceed_total(self):
        sale, _ = self.make_sale()
        r = self.client.post(reverse('sale_edit', args=[sale.pk]), {
            'invoice_no': 'INV-1', 'sale_date': date.today(), 'paid_amount': '500',
        })
        self.assertContains(r, 'cannot be more than')

    def test_sale_delete_restores_stock_and_ledger(self):
        sale, customer = self.make_sale()
        self.client.post(reverse('sale_delete', args=[sale.pk]))
        self.assertFalse(Sale.objects.filter(pk=sale.pk).exists())
        self.assertEqual(self.stock(self.product), 50)
        rows = list(CustomerLedger.objects.filter(customer=customer))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].balance, -10)
