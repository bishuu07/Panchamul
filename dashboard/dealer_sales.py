"""Sales figures for the dealer's own dashboard.

* Counter sales are dated by the invoice date, less sales returns dated
  by the return date.
* Vehicle sales are dated by when the trip was closed (that is when the
  sales are entered).
* Dues collected are payments customers made against what they owed
  (DealerCustomerPayment), dated by the payment date.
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


def today_figures(dealer, day):

    sales = DealerSale.objects.filter(dealer=dealer, sale_date=day)
    s = sales.aggregate(total=Sum('total_amount'), paid=Sum('paid_amount'), n=Count('id'))

    returns = (
        DealerSalesReturn.objects.filter(dealer=dealer, return_date=day)
        .aggregate(t=Sum('total_return_amount'))['t'] or ZERO
    )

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

    counter_total = s['total'] or ZERO
    counter_paid = s['paid'] or ZERO
    counter = counter_total - returns

    v_cash = vehicle.get('CASH', ZERO)
    v_fonepay = vehicle.get('FONEPAY', ZERO)
    v_credit = vehicle.get('CREDIT', ZERO)
    vehicle_total = v_cash + v_fonepay + v_credit

    dues_total = dues['total'] or ZERO

    return {
        'counter': counter,
        'counter_returns': returns,
        'counter_invoices': s['n'] or 0,
        'vehicle': vehicle_total,
        'vehicle_cash': v_cash,
        'vehicle_fonepay': v_fonepay,
        'vehicle_credit': v_credit,
        'sales': counter + vehicle_total,
        'dues': dues_total,
        'dues_count': dues['n'] or 0,
        # What the dealer asked to see: today's sales plus old dues
        # customers paid today.
        'total': counter + vehicle_total + dues_total,
        # Money that actually came in today.
        'received': counter_paid + v_cash + v_fonepay + dues_total,
        'credit_given': max(counter_total - counter_paid, ZERO) + v_credit,
    }


def _by_day(qs, date_field, amount_field):
    return {
        row[date_field]: row['t'] or ZERO
        for row in qs.values(date_field).annotate(t=Sum(amount_field))
    }


def sales_series(dealer, start, end, monthly=False):
    """List of buckets (one per day, or per month when ``monthly``) from
    start to end with counter, vehicle, dues and total."""

    counter = _by_day(
        DealerSale.objects.filter(dealer=dealer, sale_date__range=(start, end)),
        'sale_date', 'total_amount',
    )
    returns = _by_day(
        DealerSalesReturn.objects.filter(dealer=dealer, return_date__range=(start, end)),
        'return_date', 'total_return_amount',
    )
    dues = _by_day(
        DealerCustomerPayment.objects.filter(dealer=dealer, payment_date__range=(start, end)),
        'payment_date', 'amount',
    )
    vehicle = {
        row['d']: row['t'] or ZERO
        for row in (
            VehicleDispatchSale.objects
            .filter(dispatch__dealer=dealer, created_at__date__range=(start, end))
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

    for source, field, sign in ((counter, 'counter', 1), (returns, 'counter', -1),
                                (vehicle, 'vehicle', 1), (dues, 'dues', 1)):
        for d, amount in source.items():
            k = key(d)
            if k in buckets:
                buckets[k][field] += sign * amount

    rows = list(buckets.values())

    top = max([r['counter'] + r['vehicle'] + r['dues'] for r in rows] + [ZERO])

    for r in rows:
        r['sales'] = r['counter'] + r['vehicle']
        r['total'] = r['sales'] + r['dues']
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
