from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import ModulePermission, User
from inventory.models import Dispatch, DispatchItem, Product

from . import ledger
from .models import Dealer, DealerPayment, DealerProfile, DealerReturn


class DealerLedgerTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user('admin', password='pw', role='SUPER_ADMIN')
        self.staff = User.objects.create_user('staff', password='pw', role='COMPANY_STAFF')
        self.dealer_user = User.objects.create_user('dealer', password='pw', role='DEALER_ADMIN')

        self.dealer = Dealer.objects.create(
            name='D1', address='x', phone='1', opening_balance=100
        )
        DealerProfile.objects.create(dealer=self.dealer, admin_user=self.dealer_user)

        self.product = Product.objects.create(name='Water', unit='PCS', current_stock=50)

    def dispatch(self, no, amount, status='APPROVED', day=date(2026, 8, 1)):
        d = Dispatch.objects.create(
            dealer=self.dealer, dispatch_no=no, dispatch_date=day,
            total_amount=amount, status=status,
            charged_amount=amount if status != 'PENDING' else 0,
        )
        DispatchItem.objects.create(
            dispatch=d, product=self.product, dispatched_qty=1,
            rate=amount, amount=amount,
        )
        return d

    def balance(self):
        return ledger.dealer_balance(self.dealer)

    # --- balance rules ------------------------------------------------

    def test_only_accepted_dispatches_count(self):
        self.dispatch('D-1', 500)
        self.dispatch('D-2', 300, status='PARTIAL')
        self.dispatch('D-3', 999, status='PENDING')
        self.assertEqual(self.balance(), Decimal('900'))  # 100 + 500 + 300

    def test_returns_and_confirmed_payments_reduce_balance(self):
        self.dispatch('D-1', 500)
        DealerReturn.objects.create(
            dealer=self.dealer, return_no='R-1', return_date=date(2026, 8, 2),
            total_amount=50,
        )
        DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=200,
            payment_mode='CASH', status='CONFIRMED',
        )
        DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=70,
            payment_mode='CASH', status='PENDING', source='DEALER',
        )
        DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=80,
            payment_mode='CASH', status='REJECTED', source='DEALER',
        )
        self.assertEqual(self.balance(), Decimal('350'))  # 100 + 500 - 50 - 200

    def test_ledger_rows_running_balance_and_opening(self):
        self.dispatch('D-1', 500, day=date(2026, 8, 1))
        self.dispatch('D-2', 200, day=date(2026, 8, 10))
        DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 10), amount=300,
            payment_mode='BANK', status='CONFIRMED',
        )
        opening, rows, totals = ledger.dealer_ledger(
            self.dealer, date(2026, 8, 5), date(2026, 8, 31)
        )
        self.assertEqual(opening, Decimal('600'))
        self.assertEqual([r['type'] for r in rows], ['DISPATCH', 'PAYMENT'])
        self.assertEqual([r['balance'] for r in rows], [Decimal('800'), Decimal('500')])
        self.assertEqual(totals['closing'], Decimal('500'))

    def test_balances_match_single_dealer_balance(self):
        self.dispatch('D-1', 500)
        DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=120,
            payment_mode='CASH', status='CONFIRMED',
        )
        DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=30,
            payment_mode='CASH', status='PENDING', source='DEALER',
        )
        [d] = ledger.dealer_balances()
        self.assertEqual(d.balance, self.balance())
        self.assertEqual(d.pending, Decimal('30'))

    # --- company and dealer see the same thing ------------------------

    def test_dispatch_approval_shows_in_both_sides(self):
        d = self.dispatch('D-1', 500, status='PENDING')
        item = d.items.get()
        self.client.login(username='dealer', password='pw')
        self.client.post(reverse('dealer_dispatch_approval', args=[d.pk]), {
            f'received_{item.pk}': '1', f'damaged_{item.pk}': '0',
            f'returned_{item.pk}': '0',
        })
        self.assertEqual(self.balance(), Decimal('600'))

        dealer_page = self.client.get(reverse('company_ledger'), {'from': '2026-07-17', 'to': '2027-07-16'})
        self.assertContains(dealer_page, 'D-1')

        self.client.login(username='admin', password='pw')
        company_page = self.client.get(
            reverse('dealer_ledger', args=[self.dealer.pk]),
            {'from': '2026-07-17', 'to': '2027-07-16'},
        )
        self.assertContains(company_page, 'D-1')
        self.assertEqual(dealer_page.context['totals'], company_page.context['totals'])

    def test_company_payment_counts_immediately(self):
        self.client.login(username='admin', password='pw')
        r = self.client.post(reverse('dealer_payment_create'), {
            'dealer': self.dealer.pk, 'payment_date': '2026-08-05',
            'amount': '40', 'payment_mode': 'CASH',
        })
        self.assertRedirects(r, reverse('dealer_payment_list'), fetch_redirect_response=False)
        p = DealerPayment.objects.get()
        self.assertEqual((p.status, p.source), ('CONFIRMED', 'COMPANY'))
        self.assertEqual(self.balance(), Decimal('60'))

    def test_dealer_payment_pending_until_company_confirms(self):
        self.client.login(username='dealer', password='pw')
        self.client.post(reverse('company_payment_create'), {
            'payment_date': '2026-08-05', 'amount': '40', 'payment_mode': 'FONEPAY',
        })
        p = DealerPayment.objects.get()
        self.assertEqual((p.status, p.source, p.dealer), ('PENDING', 'DEALER', self.dealer))
        self.assertEqual(self.balance(), Decimal('100'))

        # Dealer can't confirm their own payment.
        r = self.client.post(reverse('dealer_payment_confirm', args=[p.pk]))
        self.assertEqual(r.status_code, 403)

        self.client.login(username='admin', password='pw')
        self.assertContains(self.client.get(reverse('dealer_payment_list')), 'Waiting for your confirmation')
        self.client.post(reverse('dealer_payment_confirm', args=[p.pk]))
        p.refresh_from_db()
        self.assertEqual(p.status, 'CONFIRMED')
        self.assertEqual(p.reviewed_by, self.admin)
        self.assertEqual(self.balance(), Decimal('60'))

        # Reviewing twice does nothing.
        self.client.post(reverse('dealer_payment_reject', args=[p.pk]))
        p.refresh_from_db()
        self.assertEqual(p.status, 'CONFIRMED')

    def test_rejected_payment_never_counts_and_dealer_sees_reason(self):
        p = DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=40,
            payment_mode='CASH', status='PENDING', source='DEALER',
        )
        self.client.login(username='admin', password='pw')
        self.client.post(reverse('dealer_payment_reject', args=[p.pk]), {'note': 'Not received'})
        p.refresh_from_db()
        self.assertEqual((p.status, p.review_note), ('REJECTED', 'Not received'))
        self.assertEqual(self.balance(), Decimal('100'))

        self.client.login(username='dealer', password='pw')
        self.assertContains(self.client.get(reverse('company_ledger')), 'Not received')

    def test_staff_needs_edit_permission_to_confirm(self):
        p = DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=40,
            payment_mode='CASH', status='PENDING', source='DEALER',
        )
        ModulePermission.objects.create(user=self.staff, module='PAYMENT', can_view=True)
        self.client.login(username='staff', password='pw')
        self.assertEqual(
            self.client.post(reverse('dealer_payment_confirm', args=[p.pk])).status_code, 403
        )
        ModulePermission.objects.filter(user=self.staff).update(can_edit=True)
        self.client.post(reverse('dealer_payment_confirm', args=[p.pk]))
        p.refresh_from_db()
        self.assertEqual(p.status, 'CONFIRMED')

    def test_unsafe_next_redirect_ignored(self):
        p = DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=40,
            payment_mode='CASH', status='PENDING', source='DEALER',
        )
        self.client.login(username='admin', password='pw')
        r = self.client.post(reverse('dealer_payment_confirm', args=[p.pk]),
                             {'next': 'https://evil.example.com/'})
        self.assertRedirects(r, reverse('dealer_payment_list'), fetch_redirect_response=False)

    def test_pages_render(self):
        self.dispatch('D-1', 500)
        DealerPayment.objects.create(
            dealer=self.dealer, payment_date=date(2026, 8, 3), amount=40,
            payment_mode='CASH', status='PENDING', source='DEALER',
        )
        self.client.login(username='admin', password='pw')
        for url in [
            reverse('dealer_ledger', args=[self.dealer.pk]),
            reverse('dealer_ledger', args=[self.dealer.pk]) + '?export=csv',
            reverse('dealer_payment_list'),
            reverse('dealer_payment_list') + '?status=PENDING',
            reverse('company_dealer_outstanding_report'),
            reverse('company_dealer_outstanding_report') + '?export=csv',
            reverse('dealer_payment_create') + f'?dealer={self.dealer.pk}',
            reverse('super_dashboard'),
            reverse('super_dealer_dashboard', args=[self.dealer.pk]),
            reverse('super_dealer_statement_report', args=[self.dealer.pk])
            + '?from_date=2026-07-01&to_date=2026-12-31',
        ]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

        self.client.login(username='dealer', password='pw')
        for url in [
            reverse('company_ledger'),
            reverse('company_payment_create'),
            reverse('dealer_overall_report'),
        ]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
