from decimal import Decimal

from django.test import TestCase
from django.urls import reverse



class VehicleTripLedgerTests(TestCase):
    """Cash and Fonepay sales to a named customer appear in the customer
    ledger when a trip is closed; only credit becomes debt."""

    def setUp(self):
        from datetime import date

        from accounts.models import User
        from dealers.models import Dealer, DealerProfile
        from inventory.models import DealerStock, Product

        from .models import (
            DealerCustomer, DealerVehicle, VehicleDispatch, VehicleTrip,
            VehicleTripItem,
        )

        user = User.objects.create_user('dealer', password='pw', role='DEALER_ADMIN')
        self.dealer = Dealer.objects.create(name='D', address='x', phone='1')
        DealerProfile.objects.create(dealer=self.dealer, admin_user=user)

        self.product = Product.objects.create(name='Water', unit='PCS')
        DealerStock.objects.create(dealer=self.dealer, product=self.product, quantity=0)

        self.ram = DealerCustomer.objects.create(dealer=self.dealer, name='Ram')
        self.sita = DealerCustomer.objects.create(dealer=self.dealer, name='Sita')

        vehicle = DealerVehicle.objects.create(dealer=self.dealer, vehicle_no='V1', driver_name='X')
        dispatch = VehicleDispatch.objects.create(
            dealer=self.dealer, vehicle=vehicle, dispatch_no='VD-1',
            dispatch_date=date.today(),
        )
        self.trip = VehicleTrip.objects.create(dispatch=dispatch, trip_no=1)
        self.item = VehicleTripItem.objects.create(
            trip=self.trip, product=self.product, dispatch_qty=20,
        )

        self.client.login(username='dealer', password='pw')

    def close(self, sales, returned):
        i = self.item.pk
        data = {
            f'sale_customer_{i}[]': [s[0].pk for s in sales],
            f'sale_qty_{i}[]': [s[1] for s in sales],
            f'sale_bonus_{i}[]': [s[2] for s in sales],
            f'sale_rate_{i}[]': ['10' for _ in sales],
            f'sale_payment_mode_{i}[]': [s[3] for s in sales],
            f'return_{i}': str(returned),
            f'breakage_{i}': '0', f'leakage_{i}': '0', f'sponsor_{i}': '0',
        }
        return self.client.post(reverse('vehicle_trip_close', args=[self.trip.pk]), data)

    def ledger(self, customer):
        from .models import DealerCustomerLedger
        return list(
            DealerCustomerLedger.objects.filter(customer=customer)
            .order_by('id')
            .values_list('entry_type', 'debit', 'credit', 'bonus_quantity', 'balance')
        )

    def test_cash_fonepay_and_credit_in_ledger(self):
        # Ram: 5 cash + 3 Fonepay + 2 credit (+1 bonus). Sita: 4 cash.
        self.close([
            (self.ram, '5', '1', 'CASH'),
            (self.ram, '3', '0', 'FONEPAY'),
            (self.ram, '2', '0', 'CREDIT'),
            (self.sita, '4', '0', 'CASH'),
        ], returned=5)

        self.trip.refresh_from_db()
        self.assertTrue(self.trip.is_closed)

        D = Decimal
        self.assertEqual(self.ledger(self.ram), [
            ('VEHICLE_SALE', D('100'), D('0'), D('1'), D('100')),
            ('PAYMENT', D('0'), D('50'), D('0'), D('50')),
            ('PAYMENT', D('0'), D('30'), D('0'), D('20')),
        ])
        # Pure cash customer: sale and payment both shown, nothing owed.
        self.assertEqual(self.ledger(self.sita), [
            ('VEHICLE_SALE', D('40'), D('0'), D('0'), D('40')),
            ('PAYMENT', D('0'), D('40'), D('0'), D('0')),
        ])

        from .models import DealerCustomerLedger
        refs = list(DealerCustomerLedger.objects.filter(customer=self.ram)
                    .order_by('id').values_list('reference', flat=True))
        self.assertIn('Trip 1 (VD-1)', refs[0])
        self.assertIn('cash 50.00', refs[0])
        self.assertEqual(refs[1], 'Cash paid on Trip 1 (VD-1)')
        self.assertEqual(refs[2], 'Fonepay paid on Trip 1 (VD-1)')

        page = self.client.get(reverse('dealer_customer_ledger_detail', args=[self.sita.pk]))
        self.assertContains(page, 'Cash paid on Trip 1 (VD-1)')

    def test_bonus_only_customer_gets_entry(self):
        self.close([(self.ram, '0', '2', 'CASH')], returned=18)
        self.assertEqual(self.ledger(self.ram), [
            ('VEHICLE_SALE', Decimal('0'), Decimal('0'), Decimal('2'), Decimal('0')),
        ])
