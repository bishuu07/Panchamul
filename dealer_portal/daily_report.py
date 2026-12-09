"""The dealer's daily sales report.

Built for one dealer and one date, shown in the portal and emailed to the
dealer's report emails when the last vehicle dispatch of the day closes.

* Vehicles: every vehicle dispatch dated that day. All trips of a vehicle
  are combined per product (loaded, sold, bonus, returned, breakage,
  leakage, sponsor, amount), with cash / Fonepay / credit and expenses.
* Counter: counter sales dated that day, per product, with paid / credit.
* Credit collected: customer payments dated that day.

Total sales are counted when the money comes in: counter paid (less cash
refunded on returns) + vehicle cash and Fonepay + credit collected.
Credit given that day stays in the customer ledger and counts as sales
on the day the customer pays it.
* Outstanding (as of now): what customers owe the dealer and what the
  dealer owes the company.
"""

import logging
from collections import OrderedDict
from decimal import Decimal

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db.models import Sum
from django.template.loader import render_to_string
from django.utils import timezone

from expenses.models import TripExpense

from .models import (
    DailyReportLog,
    DealerCustomerPayment,
    DealerSale,
    DealerSaleItem,
    DealerSalesReturn,
    VehicleDispatch,
    VehicleDispatchSale,
    VehicleTripItem,
)


logger = logging.getLogger(__name__)

ZERO = Decimal('0')

ITEM_FIELDS = ('loaded', 'sold', 'bonus', 'returned', 'breakage', 'leakage', 'sponsor', 'amount')


def _blank_item(product):
    row = {'product': product}
    row.update({f: ZERO for f in ITEM_FIELDS})
    return row


def _vehicle_section(dealer, day):

    dispatches = list(
        VehicleDispatch.objects
        .filter(dealer=dealer, dispatch_date=day)
        .select_related('vehicle')
        .order_by('vehicle__vehicle_no', 'id')
    )

    vehicles = OrderedDict()

    for d in dispatches:
        v = vehicles.setdefault(d.vehicle_id, {
            'vehicle': d.vehicle,
            'drivers': [],
            'dispatch_nos': [],
            'open': False,
            'trips': 0,
            'items': OrderedDict(),
            'cash': ZERO, 'fonepay': ZERO, 'credit': ZERO,
            'expenses': ZERO,
        })
        if d.driver_name and d.driver_name not in v['drivers']:
            v['drivers'].append(d.driver_name)
        v['dispatch_nos'].append(d.dispatch_no)
        v['open'] = v['open'] or d.status == 'OPEN'
        v['trips'] += d.trips.count()

    ids = [d.pk for d in dispatches]
    by_dispatch = {d.pk: d.vehicle_id for d in dispatches}

    # Quantities from the trip items (all trips combined).
    for item in (
        VehicleTripItem.objects
        .filter(trip__dispatch_id__in=ids)
        .select_related('product', 'trip')
        .order_by('product__name')
    ):
        v = vehicles[by_dispatch[item.trip.dispatch_id]]
        row = v['items'].setdefault(item.product_id, _blank_item(item.product))
        row['loaded'] += item.dispatch_qty
        row['sold'] += item.sold_qty
        row['bonus'] += item.bonus_qty
        row['returned'] += item.return_qty
        row['breakage'] += item.breakage_qty
        row['leakage'] += item.leakage_qty
        row['sponsor'] += item.sponsor_qty

    # Amounts and payment modes from the individual sales.
    for sale in VehicleDispatchSale.objects.filter(dispatch_id__in=ids).select_related('product'):
        v = vehicles[by_dispatch[sale.dispatch_id]]
        row = v['items'].setdefault(sale.product_id, _blank_item(sale.product))
        row['amount'] += sale.amount
        key = {'CASH': 'cash', 'FONEPAY': 'fonepay', 'CREDIT': 'credit'}.get(sale.payment_mode)
        if key:
            v[key] += sale.amount

    for row in (
        TripExpense.objects
        .filter(trip__dispatch_id__in=ids)
        .values('trip__dispatch_id')
        .annotate(t=Sum('amount'))
    ):
        vehicles[by_dispatch[row['trip__dispatch_id']]]['expenses'] += row['t'] or ZERO

    totals = {f: ZERO for f in ('cash', 'fonepay', 'credit', 'sales', 'expenses')}

    for v in vehicles.values():
        v['items'] = list(v['items'].values())
        v['sales'] = v['cash'] + v['fonepay'] + v['credit']
        v['net_cash'] = v['cash'] - v['expenses']
        v['item_totals'] = {f: sum((r[f] for r in v['items']), ZERO) for f in ITEM_FIELDS}
        for f in ('cash', 'fonepay', 'credit', 'sales', 'expenses'):
            totals[f] += v[f]

    totals['net_cash'] = totals['cash'] - totals['expenses']

    return list(vehicles.values()), totals, dispatches


def _counter_section(dealer, day):

    sales = DealerSale.objects.filter(dealer=dealer, sale_date=day)

    agg = sales.aggregate(total=Sum('total_amount'), paid=Sum('paid_amount'))
    total = agg['total'] or ZERO
    paid = agg['paid'] or ZERO

    items = OrderedDict()
    for it in (
        DealerSaleItem.objects
        .filter(sale__in=sales)
        .select_related('product')
        .order_by('product__name')
    ):
        row = items.setdefault(it.product_id, {
            'product': it.product, 'quantity': ZERO, 'bonus': ZERO, 'amount': ZERO,
        })
        row['quantity'] += it.quantity
        row['bonus'] += it.bonus_quantity
        row['amount'] += it.amount

    r = (
        DealerSalesReturn.objects.filter(dealer=dealer, return_date=day)
        .aggregate(t=Sum('total_return_amount'), refund=Sum('refund_amount'))
    )
    returns = r['t'] or ZERO
    refunds = r['refund'] or ZERO

    return {
        'invoices': sales.count(),
        'gross': total,
        'returns': returns,
        'refunds': refunds,
        'net': total - returns,
        'paid': paid,
        # Money actually received at the counter.
        'received': paid - refunds,
        'credit': max(total - paid, ZERO),
        'items': list(items.values()),
    }


def build_daily_report(dealer, day):

    from dashboard.dealer_metrics import customer_receivables
    from dealers.ledger import dealer_balance

    vehicles, vehicle_totals, dispatches = _vehicle_section(dealer, day)
    counter = _counter_section(dealer, day)

    dues = (
        DealerCustomerPayment.objects.filter(dealer=dealer, payment_date=day)
        .aggregate(t=Sum('amount'))['t'] or ZERO
    )

    cash_sales = counter['received'] + vehicle_totals['cash']
    vehicle_received = vehicle_totals['cash'] + vehicle_totals['fonepay']

    return {
        'dealer': dealer,
        'day': day,
        'generated_at': timezone.localtime(),
        'vehicles': vehicles,
        'vehicle_totals': vehicle_totals,
        'open_dispatches': [d for d in dispatches if d.status == 'OPEN'],
        'counter': counter,
        'dues': dues,
        'summary': {
            # Money received: credit given today is not in it.
            'total_sales': counter['received'] + vehicle_received + dues,
            'counter_sales': counter['received'],
            'vehicle_sales': vehicle_received,
            'cash_sales': cash_sales,
            'fonepay': vehicle_totals['fonepay'],
            'credit_sales': counter['credit'] + vehicle_totals['credit'],
            'dues_collected': dues,
            'expenses': vehicle_totals['expenses'],
            # Cash expected in hand: cash sales + old dues collected
            # (dues are assumed cash) - trip expenses.
            'cash_in_hand': cash_sales + dues - vehicle_totals['expenses'],
        },
        'customers_owe': customer_receivables([dealer.pk])[dealer.pk],
        'owe_company': dealer_balance(dealer),
    }


def is_last_open_dispatch_closed(dispatch):
    """True when no other vehicle dispatch of the dealer for that day is
    still open, i.e. ``dispatch`` was the last one to close."""

    return not VehicleDispatch.objects.filter(
        dealer=dispatch.dealer,
        dispatch_date=dispatch.dispatch_date,
        status='OPEN',
    ).exclude(pk=dispatch.pk).exists()


def send_daily_report(dealer, day, trigger='AUTO', user=None):
    """Email the report; always records a DailyReportLog and returns it.
    Never raises, so closing a dispatch can't fail because of email."""

    recipients = dealer.report_email_list

    log = DailyReportLog(
        dealer=dealer,
        report_date=day,
        trigger=trigger,
        recipients='\n'.join(recipients),
        sent_by=user if getattr(user, 'pk', None) else None,
    )

    if not recipients:
        log.status = 'NO_RECIPIENTS'
        log.save()
        return log

    try:
        report = build_daily_report(dealer, day)
        context = {'r': report}
        subject = (
            f'{dealer.name} daily report {day:%d %b %Y}: '
            f'sales Rs. {report["summary"]["total_sales"]:,.2f}'
        )
        message = EmailMultiAlternatives(
            subject=subject,
            body=render_to_string('dealer_portal/email/daily_report.txt', context),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=recipients,
        )
        message.attach_alternative(
            render_to_string('dealer_portal/email/daily_report.html', context),
            'text/html',
        )
        message.send()
        log.status = 'SENT'
    except Exception as e:  # SMTP down, bad credentials ...
        logger.exception('Daily report for %s on %s failed', dealer, day)
        log.status = 'FAILED'
        log.error = str(e)[:1000]

    log.save()
    return log
