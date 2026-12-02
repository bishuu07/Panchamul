"""Figures about dealers for the company admin (dashboard summary and the
dealer view page). Everything is computed from source documents."""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Max, Sum

from dealer_portal.models import (
    DealerCustomer,
    DealerCustomerLedger,
    DealerSale,
    DealerSalesReturn,
    DealerSponsor,
    VehicleDispatchSale,
)
from dealers import ledger as dealer_ledger_service
from expenses.models import DealerExpense, TripExpense
from inventory.models import DealerStock, DispatchItem


ZERO = Decimal('0')


def _sum_by(qs, key, field):
    return {
        row[key]: row['total'] or ZERO
        for row in qs.values(key).annotate(total=Sum(field))
    }


def stock_rates(dealer_ids):
    """{(dealer_id, product_id): rate} - the rate on the latest company
    dispatch of that product to that dealer. Products never dispatched to
    the dealer use the latest rate charged to any dealer."""

    latest = (
        DispatchItem.objects
        .filter(dispatch__dealer_id__in=dealer_ids)
        .values('dispatch__dealer_id', 'product_id')
        .annotate(last_id=Max('id'))
    )

    ids = [row['last_id'] for row in latest]

    rates = {
        (i.dispatch.dealer_id, i.product_id): i.rate
        for i in DispatchItem.objects.filter(pk__in=ids).select_related('dispatch')
    }

    fallback_ids = (
        DispatchItem.objects.values('product_id').annotate(last_id=Max('id'))
    )

    fallback = {
        i.product_id: i.rate
        for i in DispatchItem.objects.filter(
            pk__in=[row['last_id'] for row in fallback_ids]
        )
    }

    return rates, fallback


def dealer_stock_rows(dealer):
    """Dealer stock lines with the rate and value used for stock value."""

    rates, fallback = stock_rates([dealer.pk])

    rows = list(
        DealerStock.objects
        .filter(dealer=dealer)
        .select_related('product')
        .order_by('product__name')
    )

    for row in rows:
        row.rate = rates.get((dealer.pk, row.product_id), fallback.get(row.product_id, ZERO))
        row.value = row.quantity * row.rate

    return rows


def customer_receivables(dealer_ids):
    """{dealer_id: total customers owe that dealer} from the latest ledger
    balance of each customer (opening balance included when the customer
    has no ledger rows yet)."""

    last_rows = (
        DealerCustomerLedger.objects
        .filter(customer__dealer_id__in=dealer_ids)
        .values('customer_id')
        .annotate(last_id=Max('id'))
    )

    balances = {
        r.customer_id: r.balance
        for r in DealerCustomerLedger.objects.filter(
            pk__in=[row['last_id'] for row in last_rows]
        )
    }

    totals = defaultdict(lambda: ZERO)

    for c in DealerCustomer.objects.filter(dealer_id__in=dealer_ids).only('id', 'dealer_id', 'opening_balance'):
        totals[c.dealer_id] += balances.get(c.pk, c.opening_balance or ZERO)

    return totals


def dealer_metrics(dealers, date_from, date_to):
    """{dealer_id: dict of figures} for the given period. ``outstanding``
    (what the dealer owes the company), ``stock_value`` and
    ``customer_due`` are as of today."""

    dealers = list(dealers)
    ids = [d.pk for d in dealers]

    counter = _sum_by(
        DealerSale.objects.filter(dealer_id__in=ids, sale_date__range=(date_from, date_to)),
        'dealer_id', 'total_amount',
    )
    returns = _sum_by(
        DealerSalesReturn.objects.filter(dealer_id__in=ids, return_date__range=(date_from, date_to)),
        'dealer_id', 'total_return_amount',
    )

    vehicle_qs = VehicleDispatchSale.objects.filter(
        dispatch__dealer_id__in=ids,
        dispatch__dispatch_date__range=(date_from, date_to),
    )
    vehicle = defaultdict(lambda: defaultdict(lambda: ZERO))
    for row in vehicle_qs.values('dispatch__dealer_id', 'payment_mode').annotate(total=Sum('amount')):
        vehicle[row['dispatch__dealer_id']][row['payment_mode']] = row['total'] or ZERO

    expenses = _sum_by(
        DealerExpense.objects.filter(dealer_id__in=ids, expense_date__range=(date_from, date_to)),
        'dealer_id', 'amount',
    )
    trip_expenses = _sum_by(
        TripExpense.objects.filter(
            trip__dispatch__dealer_id__in=ids, expense_date__range=(date_from, date_to)
        ),
        'trip__dispatch__dealer_id', 'amount',
    )
    sponsor = _sum_by(
        DealerSponsor.objects.filter(dealer_id__in=ids, sponsor_date__range=(date_from, date_to)),
        'dealer_id', 'quantity',
    )

    from dealers.models import Dealer

    balances = {
        d.pk: d for d in dealer_ledger_service.dealer_balances(
            dealers=Dealer.objects.filter(pk__in=ids)
        )
    }

    rates, fallback = stock_rates(ids)
    stock_value = defaultdict(lambda: ZERO)
    for s in DealerStock.objects.filter(dealer_id__in=ids):
        rate = rates.get((s.dealer_id, s.product_id), fallback.get(s.product_id, ZERO))
        stock_value[s.dealer_id] += s.quantity * rate

    receivable = customer_receivables(ids)

    result = {}

    for d in dealers:
        v = vehicle[d.pk]
        vehicle_total = v['CASH'] + v['FONEPAY'] + v['CREDIT']
        counter_net = counter.get(d.pk, ZERO) - returns.get(d.pk, ZERO)
        result[d.pk] = {
            'counter_sales': counter_net,
            'counter_gross': counter.get(d.pk, ZERO),
            'counter_returns': returns.get(d.pk, ZERO),
            'vehicle_sales': vehicle_total,
            'vehicle_cash': v['CASH'],
            'vehicle_fonepay': v['FONEPAY'],
            'vehicle_credit': v['CREDIT'],
            'total_sales': counter_net + vehicle_total,
            'expenses': expenses.get(d.pk, ZERO) + trip_expenses.get(d.pk, ZERO),
            'sponsor_qty': sponsor.get(d.pk, ZERO),
            'outstanding': balances[d.pk].balance,
            'pending_payments': balances[d.pk].pending,
            'stock_value': stock_value[d.pk],
            'customer_due': receivable[d.pk],
        }

    return result
