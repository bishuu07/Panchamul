"""
Dealer account with the company: the single dealer ledger.

Both the company side and the dealer portal read from here, so they
always show the same numbers. Nothing is stored. Every figure is built
from the source documents:

    + dealer opening balance
    + dispatches the dealer has accepted   (debit: received goods only;
                                            transit loss is the company's)
    - dealer returns to the company        (credit)
    - CONFIRMED dealer payments            (credit)

Pending and rejected payments never change the balance.

Balance > 0  -> dealer owes the company.
Balance < 0  -> dealer has paid in advance.
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import DecimalField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from inventory.models import Dispatch

from .models import Dealer, DealerPayment, DealerReturn


ZERO = Decimal('0')

_MONEY = DecimalField(max_digits=16, decimal_places=2)

# A dispatch counts once the dealer has accepted it.
CHARGED_DISPATCH_STATUSES = ('APPROVED', 'PARTIAL')


def charged_dispatches(dealer=None):
    qs = Dispatch.objects.filter(status__in=CHARGED_DISPATCH_STATUSES)
    return qs.filter(dealer=dealer) if dealer is not None else qs


def confirmed_payments(dealer=None):
    qs = DealerPayment.objects.filter(status='CONFIRMED')
    return qs.filter(dealer=dealer) if dealer is not None else qs


def _sum(qs, field):
    return qs.aggregate(t=Sum(field))['t'] or ZERO


def dealer_balance(dealer, date_to=None):
    """Amount the dealer owes the company up to ``date_to`` (inclusive)."""

    dispatches = charged_dispatches(dealer)
    returns = DealerReturn.objects.filter(dealer=dealer)
    payments = confirmed_payments(dealer)

    if date_to is not None:
        dispatches = dispatches.filter(dispatch_date__lte=date_to)
        returns = returns.filter(return_date__lte=date_to)
        payments = payments.filter(payment_date__lte=date_to)

    return (
        dealer.opening_balance
        + _sum(dispatches, 'charged_amount')
        - _sum(returns, 'total_amount')
        - _sum(payments, 'amount')
    )


def _correlated_sum(queryset, group_field, sum_field):
    return Coalesce(
        Subquery(
            queryset.order_by()
            .values(group_field)
            .annotate(t=Sum(sum_field))
            .values('t')[:1],
            output_field=_MONEY,
        ),
        Value(ZERO),
        output_field=_MONEY,
    )


def dealer_balances(date_to=None, dealers=None):
    """Dealers annotated with ``dispatched``, ``returned``, ``paid``,
    ``pending`` (unconfirmed payments) and ``balance``."""

    dispatches = charged_dispatches().filter(dealer=OuterRef('pk'))
    returns = DealerReturn.objects.filter(dealer=OuterRef('pk'))
    payments = confirmed_payments().filter(dealer=OuterRef('pk'))
    pending = DealerPayment.objects.filter(
        dealer=OuterRef('pk'), status='PENDING'
    )

    if date_to is not None:
        dispatches = dispatches.filter(dispatch_date__lte=date_to)
        returns = returns.filter(return_date__lte=date_to)
        payments = payments.filter(payment_date__lte=date_to)

    dealers = dealers if dealers is not None else Dealer.objects.all()

    dealers = dealers.annotate(
        dispatched=_correlated_sum(dispatches, 'dealer', 'charged_amount'),
        returned=_correlated_sum(returns, 'dealer', 'total_amount'),
        paid=_correlated_sum(payments, 'dealer', 'amount'),
        pending=_correlated_sum(pending, 'dealer', 'amount'),
    ).order_by('name')

    result = []

    for d in dealers:
        d.balance = d.opening_balance + d.dispatched - d.returned - d.paid
        result.append(d)

    return result


def dealer_ledger(dealer, date_from, date_to):
    """Statement for one dealer between two dates (inclusive).

    Returns ``(opening, rows, totals)``. Each row is a dict with date,
    type, reference, description, debit, credit, balance and the id of
    the source record.
    """

    opening = dealer_balance(dealer, date_from - timedelta(days=1))

    entries = []

    for d in charged_dispatches(dealer).filter(
        dispatch_date__gte=date_from, dispatch_date__lte=date_to
    ):
        entries.append({
            'date': d.dispatch_date,
            'sort': (d.dispatch_date, 0, d.pk),
            'type': 'DISPATCH',
            'type_label': 'Dispatch',
            'reference': d.dispatch_no,
            'description': (
                'Goods received from company'
                + (
                    f' (dispatched Rs. {d.total_amount:,.2f}; wasted, '
                    'leakage or returns not charged)'
                    if d.charged_amount != d.total_amount else ''
                )
            ),
            'debit': d.charged_amount,
            'credit': ZERO,
            'source_id': d.pk,
        })

    for r in DealerReturn.objects.filter(
        dealer=dealer, return_date__gte=date_from, return_date__lte=date_to
    ):
        entries.append({
            'date': r.return_date,
            'sort': (r.return_date, 1, r.pk),
            'type': 'RETURN',
            'type_label': 'Return',
            'reference': r.return_no,
            'description': r.remarks or 'Goods returned to company',
            'debit': ZERO,
            'credit': r.total_amount,
            'source_id': r.pk,
        })

    for p in confirmed_payments(dealer).filter(
        payment_date__gte=date_from, payment_date__lte=date_to
    ):
        description = p.get_payment_mode_display()
        if p.source == 'DEALER':
            description += ' (entered by dealer)'
        if p.remarks:
            description += f' - {p.remarks}'

        entries.append({
            'date': p.payment_date,
            'sort': (p.payment_date, 2, p.pk),
            'type': 'PAYMENT',
            'type_label': 'Payment',
            'reference': p.reference_no or '',
            'description': description,
            'debit': ZERO,
            'credit': p.amount,
            'source_id': p.pk,
        })

    entries.sort(key=lambda e: e['sort'])

    balance = opening
    total_debit = ZERO
    total_credit = ZERO

    for e in entries:
        balance += e['debit'] - e['credit']
        e['balance'] = balance
        total_debit += e['debit']
        total_credit += e['credit']

    return opening, entries, {
        'debit': total_debit,
        'credit': total_credit,
        'closing': balance,
    }
