"""Sales figures for the dealer's own dashboard.

Sales are counted when the money comes in, not when goods go out on
credit. Credit stays in the customer ledger and becomes sales on the day
the customer pays it.

* Counter: what was paid on invoices dated that day, less cash refunded
  on sales returns dated that day.
* Vehicle: cash and Fonepay sales, dated by when the trip was closed
  (that is when the sales are entered). Vehicle credit is not counted.
* Credit collected: payments customers made against what they owed
  (DealerCustomerPayment), dated by the payment date. This is where
  counter and vehicle credit is counted once it is paid.
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate

from dealer_portal.models import (
    DealerCustomerPayment,
    DealerSale,
    DealerSalesReturn,
    VehicleDispatchSale,
)


ZERO = Decimal('0')

PAID_MODES = ('CASH', 'FONEPAY')


def today_figures(dealer, day):

    sales = DealerSale.objects.filter(dealer=dealer, sale_date=day)
    s = sales.aggregate(total=Sum('total_amount'), paid=Sum('paid_amount'), n=Count('id'))

    r = (
        DealerSalesReturn.objects.filter(dealer=dealer, return_date=day)
        .aggregate(total=Sum('total_return_amount'), refund=Sum('refund_amount'))
    )
    returns = r['total'] or ZERO
    refunds = r['refund'] or ZERO

    vehicle = {
        row['payment_mode']: row['total'] or ZERO
        for row in (
            VehicleDispatchSale.objects
            .filter(dispatch__dealer=dealer, created_at__date=day)
            .values('payment_mode')
            .annotate(total=Sum('amount'))
        )
    }

    dues = DealerCustomerPayment.objects.filter(dealer=dealer, payment_date=day).aggregate(
        total=Sum('amount'), n=Count('id')
    )

    counter_billed = s['total'] or ZERO
    counter_paid = s['paid'] or ZERO
    counter_credit = max(counter_billed - counter_paid, ZERO)
    counter = counter_paid - refunds

    v_cash = vehicle.get('CASH', ZERO)
    v_fonepay = vehicle.get('FONEPAY', ZERO)
    v_credit = vehicle.get('CREDIT', ZERO)
    vehicle_total = v_cash + v_fonepay

    dues_total = dues['total'] or ZERO

    sales_total = counter + vehicle_total + dues_total

    return {
        'counter': counter,
        'counter_billed': counter_billed,
        'counter_credit': counter_credit,
        'counter_returns': returns,
        'counter_refunds': refunds,
        'counter_invoices': s['n'] or 0,
        'vehicle': vehicle_total,
        'vehicle_cash': v_cash,
        'vehicle_fonepay': v_fonepay,
        'vehicle_credit': v_credit,
        'dues': dues_total,
        'dues_count': dues['n'] or 0,
        # Today's sales = money received today (paid sales + credit
        # collected). Credit given today is not in it.
        'sales': sales_total,
        'total': sales_total,
        # Given on credit today: kept in the customer ledger, counted as
        # sales when the customer pays.
        'credit_given': counter_credit + v_credit,
    }


def _by_day(qs, date_field, amount_field):
    return {
        row[date_field]: row['t'] or ZERO
        for row in qs.values(date_field).annotate(t=Sum(amount_field))
    }


def sales_series(dealer, start, end, monthly=False):
    """List of buckets (one per day, or per month when ``monthly``) from
    start to end with counter, vehicle, dues (credit collected) and total,
    all counted as money received."""

    counter = _by_day(
        DealerSale.objects.filter(dealer=dealer, sale_date__range=(start, end)),
        'sale_date', 'paid_amount',
    )
    refunds = _by_day(
        DealerSalesReturn.objects.filter(dealer=dealer, return_date__range=(start, end)),
        'return_date', 'refund_amount',
    )
    dues = _by_day(
        DealerCustomerPayment.objects.filter(dealer=dealer, payment_date__range=(start, end)),
        'payment_date', 'amount',
    )
    vehicle = {
        row['d']: row['t'] or ZERO
        for row in (
            VehicleDispatchSale.objects
            .filter(
                dispatch__dealer=dealer,
                payment_mode__in=PAID_MODES,
                created_at__date__range=(start, end),
            )
            .annotate(d=TruncDate('created_at'))
            .values('d')
            .annotate(t=Sum('amount'))
        )
    }

    def key(day):
        return day.replace(day=1) if monthly else day

    buckets = {}
    day = start
    while day <= end:
        k = key(day)
        if k not in buckets:
            buckets[k] = {'date': k, 'counter': ZERO, 'vehicle': ZERO, 'dues': ZERO}
        day += timedelta(days=1)

    for source, field, sign in ((counter, 'counter', 1), (refunds, 'counter', -1),
                                (vehicle, 'vehicle', 1), (dues, 'dues', 1)):
        for d, amount in source.items():
            k = key(d)
            if k in buckets:
                buckets[k][field] += sign * amount

    rows = list(buckets.values())

    for r in rows:
        r['total'] = r['counter'] + r['vehicle'] + r['dues']
        r['sales'] = r['total']

    top = max([r['total'] for r in rows] + [ZERO])

    for r in rows:
        r['height'] = int(r['total'] / top * 100) if top > 0 and r['total'] > 0 else 0

    return rows


def range_bounds(choice, today, fiscal_year):
    """(label, start, end, monthly) for week / month / year."""

    if choice == 'month':
        return 'This month', today.replace(day=1), today, False

    if choice == 'year':
        start = fiscal_year.start_date if fiscal_year else today.replace(month=1, day=1)
        if start > today:
            start = today.replace(day=1)
        name = f'FY {fiscal_year.name}' if fiscal_year else 'This year'
        return name, start, today, True

    # Week starting Sunday, as used in Nepal.
    start = today - timedelta(days=(today.weekday() + 1) % 7)
    return 'This week', start, today, False
