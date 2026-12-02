import json
import shutil
import tempfile
import zipfile
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from accounts.models import ModulePermission, PermissionLog, User
from dealers.models import Dealer
from inventory.ledger import item_ledger, reconciliation, stock_summary
from inventory.models import (
    InventoryLedger,
    MaterialIssue,
    MaterialIssueItem,
    Product,
    Production,
    ProductionItem,
    RawMaterial,
    RawMaterialPurchase,
    RawMaterialPurchaseItem,
    Supplier,
)
from inventory.stock import ClosedPeriod, InsufficientStock, change_product_stock

from .calendar import bs_year_for, fiscal_year_bounds, fiscal_year_name
from .models import BackupRecord, FiscalYear
from .services import (
    assert_date_open,
    close_fiscal_year,
    get_current_fiscal_year,
    reopen_fiscal_year,
    reset_cache,
)


class CalendarTests(TestCase):

    def test_known_fiscal_years(self):
        self.assertEqual(fiscal_year_bounds(2082), (date(2025, 7, 17), date(2026, 7, 16)))
        self.assertEqual(fiscal_year_bounds(2083), (date(2026, 7, 17), date(2027, 7, 16)))
        self.assertEqual(fiscal_year_name(2083), '2083/84')
        self.assertEqual(fiscal_year_name(2099), '2099/00')

    def test_bs_year_for_dates_around_shrawan_1(self):
        self.assertEqual(bs_year_for(date(2026, 7, 16)), 2082)  # last day of Ashadh
        self.assertEqual(bs_year_for(date(2026, 7, 17)), 2083)  # 1 Shrawan
        self.assertEqual(bs_year_for(date(2026, 1, 1)), 2082)
        self.assertEqual(bs_year_for(date(2026, 11, 20)), 2083)


class BackupDirMixin:

    def setUp(self):
        super().setUp()
        self.backup_dir = tempfile.mkdtemp()
        override = override_settings(BACKUP_DIR=self.backup_dir)
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.backup_dir, ignore_errors=True)
        reset_cache()
        self.addCleanup(reset_cache)


class RolloverTests(BackupDirMixin, TestCase):

    def test_creates_current_year(self):
        fy = get_current_fiscal_year(today=date(2026, 11, 20))
        self.assertEqual(fy.name, '2083/84')
        self.assertTrue(fy.is_current)

    def test_moves_to_next_year_and_backs_up_old_one(self):

        old = get_current_fiscal_year(today=date(2026, 7, 16))
        self.assertEqual(old.name, '2082/83')

        new = get_current_fiscal_year(today=date(2026, 7, 17))

        self.assertEqual(new.name, '2083/84')
        self.assertEqual(FiscalYear.objects.filter(is_current=True).get(), new)

        old.refresh_from_db()
        self.assertFalse(old.is_current)
        self.assertEqual(old.status, 'OPEN')  # late entries still allowed
        self.assertTrue(BackupRecord.objects.filter(fiscal_year=old, kind='FISCAL_YEAR').exists())


class LedgerAndClosingTests(BackupDirMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('boss', password='pw', role='SUPER_ADMIN')
        self.supplier = Supplier.objects.create(name='S1')
        self.cap = RawMaterial.objects.create(name='Cap', unit='PCS')
        self.water = Product.objects.create(name='Water 1L', unit='PCS')
        self.dealer = Dealer.objects.create(name='D1', address='x', phone='1')

        self.old = get_current_fiscal_year(today=date(2026, 7, 1))   # 2082/83
        self.new = get_current_fiscal_year(today=date(2026, 8, 1))   # 2083/84

    def _purchase(self, day, qty):
        p = RawMaterialPurchase.objects.create(
            supplier=self.supplier, invoice_number=f'INV{day}', purchase_date=day, created_by=self.user
        )
        return RawMaterialPurchaseItem.objects.create(
            purchase=p, raw_material=self.cap, quantity=qty, rate=2, amount=qty * 2
        )

    def _produce(self, day, qty):
        prod = Production.objects.create(batch_number=f'B{day}', production_date=day, created_by=self.user)
        return ProductionItem.objects.create(production=prod, product=self.water, quantity_produced=qty)

    def test_every_movement_is_posted_with_its_document_date(self):

        self._purchase(date(2026, 5, 1), Decimal('100'))
        issue = MaterialIssue.objects.create(issue_date=date(2026, 7, 20), issued_by=self.user)
        MaterialIssueItem.objects.create(issue=issue, raw_material=self.cap, quantity=Decimal('30'))

        rows = list(InventoryLedger.objects.filter(material=self.cap).order_by('date'))
        self.assertEqual([(r.txn_type, r.date, r.net) for r in rows], [
            ('PURCHASE', date(2026, 5, 1), Decimal('100')),
            ('ISSUE', date(2026, 7, 20), Decimal('-30')),
        ])

        data = item_ledger('MATERIAL', self.cap, self.new.start_date, self.new.end_date)
        self.assertEqual(data['opening'], Decimal('100'))
        self.assertEqual(data['closing'], Decimal('70'))
        self.assertEqual(reconciliation(), [])

    def test_edit_and_delete_post_reversals(self):

        item = self._purchase(date(2026, 8, 5), Decimal('10'))
        item.quantity = Decimal('12')
        item.save()
        item.delete()

        self.cap.refresh_from_db()
        self.assertEqual(self.cap.current_stock, 0)
        self.assertEqual(InventoryLedger.objects.filter(material=self.cap, is_reversal=True).count(), 2)
        self.assertEqual(reconciliation(), [])

    def test_stock_summary_columns(self):

        self._produce(date(2026, 7, 1), Decimal('50'))   # old year
        self._produce(date(2026, 8, 2), Decimal('20'))   # new year
        change_product_stock(self.water, -15, entry={
            'date': date(2026, 8, 3), 'txn_type': 'DISPATCH', 'reference': 'D1'
        })

        data = stock_summary('PRODUCT', self.new.start_date, self.new.end_date)
        row = next(r for r in data['rows'] if r['item'] == self.water)

        self.assertEqual(row['opening'], Decimal('50'))
        self.assertEqual(row['total_in'], Decimal('20'))
        self.assertEqual(row['total_out'], Decimal('15'))
        self.assertEqual(row['closing'], Decimal('55'))

    def test_close_year_records_closing_stock_and_locks_it(self):

        self._produce(date(2026, 7, 1), Decimal('50'))
        self._produce(date(2026, 8, 2), Decimal('20'))   # after year end: not in closing

        close_fiscal_year(self.old, user=self.user, today=date(2026, 9, 1))

        self.old.refresh_from_db()
        self.assertEqual(self.old.status, 'CLOSED')
        closing = self.old.closing_stock.get(item_type='PRODUCT', product=self.water)
        self.assertEqual(closing.quantity, Decimal('50'))
        self.assertEqual(
            set(BackupRecord.objects.values_list('kind', flat=True)), {'FISCAL_YEAR', 'FULL'}
        )

        with self.assertRaises(ValidationError):
            assert_date_open(date(2026, 7, 10))
        assert_date_open(date(2026, 7, 17))

        with self.assertRaises(ClosedPeriod):
            self._produce(date(2026, 7, 10), Decimal('5'))
        self.assertTrue(issubclass(ClosedPeriod, InsufficientStock))

        reopen_fiscal_year(self.old)
        self._produce(date(2026, 7, 10), Decimal('5'))

    def test_cannot_close_unfinished_year(self):
        with self.assertRaises(ValidationError):
            close_fiscal_year(self.new, today=date(2026, 9, 1))

    def test_fiscal_year_backup_contents(self):

        self._purchase(date(2026, 5, 1), Decimal('7'))   # old year
        self._purchase(date(2026, 8, 1), Decimal('9'))   # new year

        record = __import__('fiscal.backup', fromlist=['x']).create_fiscal_year_backup(self.old)

        with zipfile.ZipFile(f'{self.backup_dir}/{record.file_name}') as z:
            names = z.namelist()
            manifest = json.loads(z.read('manifest.json'))
            data = json.loads(z.read('data.json'))

        self.assertIn('README.txt', names)
        self.assertIn('csv/inventory_RawMaterialPurchase.csv', names)
        self.assertEqual(manifest['tables']['inventory.RawMaterialPurchase'], 1)
        self.assertEqual(manifest['tables']['inventory.RawMaterialPurchaseItem'], 1)
        users = [row for row in data if row['model'] == 'accounts.user']
        self.assertTrue(users)  # master data included


class FiscalViewTests(BackupDirMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user('boss', password='pw', role='SUPER_ADMIN')
        self.staff = User.objects.create_user('clerk', password='pw', role='COMPANY_STAFF')

    def test_pages_are_super_admin_only(self):

        self.client.force_login(self.staff)
        for name in ('fiscal:year_list', 'fiscal:backup_list'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)

        self.client.force_login(self.admin)
        for name in ('fiscal:year_list', 'fiscal:backup_list'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_create_and_download_full_backup(self):

        self.client.force_login(self.admin)
        self.client.post(reverse('fiscal:backup_create'))

        record = BackupRecord.objects.get(kind='FULL')
        response = self.client.get(reverse('fiscal:backup_download', args=[record.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(b''.join(response.streaming_content).startswith(b'SQLite format 3'))

    def test_year_switcher_filters_lists(self):

        get_current_fiscal_year()
        old = FiscalYear.objects.create(
            bs_year=2070, name='2070/71', start_date=date(2013, 7, 16), end_date=date(2014, 7, 16)
        )
        supplier = Supplier.objects.create(name='S')
        RawMaterialPurchase.objects.create(supplier=supplier, invoice_number='OLD-1', purchase_date=date(2014, 1, 1))

        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(reverse('purchase_list')), 'OLD-1')

        self.client.post(reverse('fiscal:select_year'), {'fiscal_year': old.pk})
        self.assertContains(self.client.get(reverse('purchase_list')), 'OLD-1')


class PermissionTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user('boss', password='pw', role='SUPER_ADMIN')
        self.staff = User.objects.create_user('clerk', password='pw', role='COMPANY_STAFF')

    def test_edit_saves_flags_implies_view_and_logs(self):

        self.client.force_login(self.admin)
        self.client.post(reverse('permission_edit', args=[self.staff.pk]), {
            'PURCHASE__can_add': 'on',
            'REPORT__can_view': 'on',
        })

        purchase = ModulePermission.objects.get(user=self.staff, module='PURCHASE')
        self.assertTrue(purchase.can_view and purchase.can_add)
        self.assertFalse(purchase.can_delete)
        self.assertFalse(ModulePermission.objects.filter(user=self.staff, module='SALES').exists())
        self.assertIn('Suppliers & Purchases', PermissionLog.objects.get(user=self.staff).summary)

        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('purchase_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('purchase_create')).status_code, 200)
        self.assertEqual(self.client.get(reverse('reports:stock_summary')).status_code, 200)
        self.assertEqual(self.client.get(reverse('issue_list')).status_code, 403)

    def test_disable_staff_login(self):

        self.client.force_login(self.admin)
        self.client.post(reverse('staff_toggle_active', args=[self.staff.pk]))

        self.staff.refresh_from_db()
        self.assertFalse(self.staff.is_active)
        self.assertFalse(self.client.login(username='clerk', password='pw'))


class AdjustmentTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user('boss', password='pw', role='SUPER_ADMIN')
        self.water = Product.objects.create(name='Water', unit='PCS', current_stock=40)
        InventoryLedger.objects.create(
            item_type='PRODUCT', product=self.water, date=date(2026, 8, 1),
            txn_type='OPENING', qty_in=40, balance_after=40,
        )

    def test_adjustment_sets_counted_quantity(self):

        self.client.force_login(self.admin)
        response = self.client.post(reverse('adjustment_create'), {
            'item': f'PRODUCT:{self.water.pk}',
            'adjustment_date': '2026-08-10',
            'counted_qty': '37',
            'reason': 'DAMAGE',
        })

        self.assertRedirects(response, reverse('adjustment_list'))
        self.water.refresh_from_db()
        self.assertEqual(self.water.current_stock, Decimal('37'))
        row = InventoryLedger.objects.get(txn_type='ADJUSTMENT')
        self.assertEqual(row.qty_out, Decimal('3'))
        self.assertEqual(reconciliation(), [])


class SalesAndExpenseLockTests(TestCase):
    """Closed fiscal years are read-only for sales, returns, customer
    payments and company expenses too."""

    CLOSED_DAY = date(2026, 5, 1)   # FY 2082/83
    OPEN_DAY = date(2026, 8, 1)     # FY 2083/84

    def setUp(self):
        from expenses.models import CompanyExpense
        from sales.models import Customer, Sale

        reset_cache()
        self.addCleanup(reset_cache)

        # The fiscal migration may already have created these rows.
        FiscalYear.objects.update_or_create(bs_year=2082, defaults=dict(
            name='2082/83', status='CLOSED',
            start_date=date(2025, 7, 17), end_date=date(2026, 7, 16),
        ))
        FiscalYear.objects.update_or_create(bs_year=2083, defaults=dict(
            name='2083/84', status='OPEN',
            start_date=date(2026, 7, 17), end_date=date(2027, 7, 16),
        ))

        self.admin = User.objects.create_user('boss', password='pw', role='SUPER_ADMIN')
        self.customer = Customer.objects.create(name='Ram')
        self.old_sale = Sale.objects.create(
            customer=self.customer, invoice_no='OLD-1', sale_date=self.CLOSED_DAY
        )
        self.old_expense = CompanyExpense.objects.create(
            expense_date=self.CLOSED_DAY, category='OFFICE', amount=500
        )
        self.client.force_login(self.admin)

    # -- forms ---------------------------------------------------------

    def test_sale_payment_and_return_forms_reject_closed_dates(self):
        from sales.forms import CustomerPaymentForm, SaleForm, SalesReturnForm

        sale = SaleForm({'customer': self.customer.pk, 'invoice_no': 'X1',
                         'sale_date': self.CLOSED_DAY, 'paid_amount': 0})
        payment = CustomerPaymentForm({'customer': self.customer.pk,
                                       'payment_date': self.CLOSED_DAY, 'amount': 10})
        ret = SalesReturnForm({'return_no': 'R1', 'sale': self.old_sale.pk,
                               'return_date': self.CLOSED_DAY})

        for form, field in ((sale, 'sale_date'), (payment, 'payment_date'), (ret, 'return_date')):
            self.assertFalse(form.is_valid())
            self.assertIn('2082/83 is closed', form.errors[field][0])

        open_payment = CustomerPaymentForm({'customer': self.customer.pk,
                                            'payment_date': self.OPEN_DAY, 'amount': 10})
        self.assertTrue(open_payment.is_valid(), open_payment.errors)

    def test_cannot_move_a_locked_record_into_an_open_year(self):
        from sales.forms import SaleForm

        form = SaleForm({'customer': self.customer.pk, 'invoice_no': 'OLD-1',
                         'sale_date': self.OPEN_DAY, 'paid_amount': 0},
                        instance=self.old_sale)

        self.assertFalse(form.is_valid())
        self.assertIn('can no longer be changed', form.non_field_errors()[0])

    # -- views ---------------------------------------------------------

    def test_sale_create_page_shows_the_lock_and_saves_nothing(self):
        from sales.models import Sale

        response = self.client.post(reverse('sale_create'), {
            'customer': self.customer.pk, 'invoice_no': 'NEW-1',
            'sale_date': self.CLOSED_DAY, 'paid_amount': 0, 'items_json': '[]',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'FY 2082/83 is closed')
        self.assertFalse(Sale.objects.filter(invoice_no='NEW-1').exists())

    def test_customer_payment_page_rejects_closed_date(self):
        from sales.models import CustomerPayment

        response = self.client.post(reverse('customer_payment_create'), {
            'customer': self.customer.pk, 'payment_date': self.CLOSED_DAY, 'amount': 50,
        })

        self.assertContains(response, 'FY 2082/83 is closed')
        self.assertFalse(CustomerPayment.objects.exists())

    def test_expense_create_rejects_closed_date_but_allows_open_one(self):
        from expenses.models import CompanyExpense

        response = self.client.post(reverse('company_expense_create'), {
            'expense_date': self.CLOSED_DAY, 'category': 'OFFICE', 'amount': 100,
        })
        self.assertContains(response, 'FY 2082/83 is closed')

        response = self.client.post(reverse('company_expense_create'), {
            'expense_date': self.OPEN_DAY, 'category': 'OFFICE', 'amount': 100,
        })
        self.assertRedirects(response, reverse('company_expense_list'))
        self.assertEqual(CompanyExpense.objects.count(), 2)

    def test_locked_expense_cannot_be_edited_or_deleted(self):
        from expenses.models import CompanyExpense

        list_url = reverse('company_expense_list')

        edit = self.client.post(
            reverse('company_expense_edit', args=[self.old_expense.pk]),
            {'expense_date': self.OPEN_DAY, 'category': 'OFFICE', 'amount': 1},
        )
        self.assertRedirects(edit, list_url, fetch_redirect_response=False)

        delete = self.client.post(reverse('company_expense_delete', args=[self.old_expense.pk]))
        self.assertRedirects(delete, list_url, fetch_redirect_response=False)

        self.old_expense.refresh_from_db()
        self.assertEqual(self.old_expense.amount, 500)
        self.assertEqual(self.old_expense.expense_date, self.CLOSED_DAY)
        self.assertTrue(CompanyExpense.objects.filter(pk=self.old_expense.pk).exists())

        page = self.client.get(list_url)
        self.assertContains(page, 'FY 2082/83 is closed')

    def test_dealer_payment_rejects_closed_date(self):
        from dealers.models import Dealer, DealerLedger, DealerPayment

        dealer = Dealer.objects.create(name='D1', address='x', phone='1')

        response = self.client.post(reverse('dealer_payment_create'), {
            'dealer': dealer.pk, 'payment_date': self.CLOSED_DAY, 'amount': 200,
            'payment_mode': DealerPayment._meta.get_field('payment_mode').choices[0][0],
        })

        self.assertContains(response, 'FY 2082/83 is closed')
        self.assertFalse(DealerPayment.objects.exists())
        self.assertFalse(DealerLedger.objects.exists())

        response = self.client.post(reverse('dealer_payment_create'), {
            'dealer': dealer.pk, 'payment_date': self.OPEN_DAY, 'amount': 200,
            'payment_mode': DealerPayment._meta.get_field('payment_mode').choices[0][0],
        })
        self.assertRedirects(response, reverse('dealer_payment_list'), fetch_redirect_response=False)
        self.assertEqual(DealerPayment.objects.count(), 1)
