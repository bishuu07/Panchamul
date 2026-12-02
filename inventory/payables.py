"""
Supplier payables: what the company owes each supplier.

Nothing here is stored. Every figure is built from the supplier's
opening balance, its purchases (credit = we owe more) and its payments
(debit = we owe less), so editing or deleting a purchase or payment can
never leave a stale balance behind.

Balance > 0  -> company still has to pay the supplier.
Balance < 0  -> company has paid in advance.
"""

from decimal import Decimal

from django.db.models import (
    DecimalField,
    ExpressionWrapper,
    F,
    OuterRef,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce

from .models import (
    RawMaterialPurchase,
    RawMaterialPurchaseItem,
    Supplier,
    SupplierPayment,
)


ZERO = Decimal('0')

_MONEY = DecimalField(max_digits=16, decimal_places=2)


# Sums use correlated subqueries rather than Sum() across joins, so that
# purchase items and payments never multiply each other's rows.


def purchases_with_totals(queryset=None):
    """Purchases annotated with ``total``, ``paid`` (payments made
    against that invoice) and ``due``."""

    queryset = queryset if queryset is not None else RawMaterialPurchase.objects.all()

    items_total = Coalesce(
        Subquery(
            RawMaterialPurchaseItem.objects
            .filter(purchase=OuterRef('pk'))
            .order_by()
            .values('purchase')
            .annotate(t=Sum('amount'))
            .values('t')[:1],
            output_field=_MONEY,
        ),
        Value(ZERO),
        output_field=_MONEY,
    )

    paid_total = Coalesce(
        Subquery(
            SupplierPayment.objects
            .filter(purchase=OuterRef('pk'))
            .order_by()
            .values('purchase')
            .annotate(t=Sum('amount'))
            .values('t')[:1],
            output_field=_MONEY,
        ),
        Value(ZERO),
        output_field=_MONEY,
    )

    return queryset.annotate(
        total=items_total,
        paid=paid_total,
    ).annotate(
        due=ExpressionWrapper(F('total') - F('paid'), output_field=_MONEY),
    )


def supplier_balances(date_to=None, include_inactive=True):
    """Every supplier with opening, purchased, paid and balance up to
    ``date_to`` (inclusive; ``None`` = all time)."""

    purchase_items = RawMaterialPurchaseItem.objects.filter(
        purchase__supplier=OuterRef('pk')
    )
    payments = SupplierPayment.objects.filter(supplier=OuterRef('pk'))

    if date_to is not None:
        purchase_items = purchase_items.filter(purchase__purchase_date__lte=date_to)
        payments = payments.filter(payment_date__lte=date_to)

    purchased = Coalesce(
        Subquery(
            purchase_items.order_by()
            .values('purchase__supplier')
            .annotate(t=Sum('amount'))
            .values('t')[:1],
            output_field=_MONEY,
        ),
        Value(ZERO),
        output_field=_MONEY,
    )

    paid = Coalesce(
        Subquery(
            payments.order_by()
            .values('supplier')
            .annotate(t=Sum('amount'))
            .values('t')[:1],
            output_field=_MONEY,
        ),
        Value(ZERO),
        output_field=_MONEY,
    )

    suppliers = Supplier.objects.all()

    if not include_inactive:
        suppliers = suppliers.filter(is_active=True)

    suppliers = suppliers.annotate(purchased=purchased, paid=paid).order_by('name')

    result = []

    for s in suppliers:
        s.balance = s.opening_balance + s.purchased - s.paid
        result.append(s)

    return result


def supplier_balance(supplier, date_to=None):
    """Amount owed to one supplier up to ``date_to`` (inclusive)."""

    purchases = RawMaterialPurchaseItem.objects.filter(purchase__supplier=supplier)
    payments = SupplierPayment.objects.filter(supplier=supplier)

    if date_to is not None:
        purchases = purchases.filter(purchase__purchase_date__lte=date_to)
        payments = payments.filter(payment_date__lte=date_to)

    purchased = purchases.aggregate(t=Sum('amount'))['t'] or ZERO
    paid = payments.aggregate(t=Sum('amount'))['t'] or ZERO

    return supplier.opening_balance + purchased - paid


def supplier_ledger(supplier, date_from, date_to):
    """Statement for one supplier between two dates (inclusive).

    Returns ``(opening, rows, totals)``. ``opening`` is the balance at the
    start of ``date_from`` (supplier opening balance plus all earlier
    activity). Each row is a dict with date, type, reference, description,
    debit (paid), credit (purchased), balance and a link target.
    """

    from datetime import timedelta

    opening = supplier_balance(supplier, date_from - timedelta(days=1))

    entries = []

    purchases = purchases_with_totals(
        RawMaterialPurchase.objects.filter(
            supplier=supplier,
            purchase_date__gte=date_from,
            purchase_date__lte=date_to,
        )
    )

    for p in purchases:
        entries.append({
            'date': p.purchase_date,
            'sort': (p.purchase_date, 0, p.created_at, p.pk),
            'type': 'PURCHASE',
            'reference': p.invoice_number,
            'description': p.remarks or 'Raw material purchase',
            'debit': ZERO,
            'credit': p.total,
            'purchase_id': p.pk,
            'payment_id': None,
        })

    payments = SupplierPayment.objects.filter(
        supplier=supplier,
        payment_date__gte=date_from,
        payment_date__lte=date_to,
    ).select_related('purchase')

    for pay in payments:
        description = pay.get_payment_method_display()
        if pay.purchase_id:
            description += f' - against {pay.purchase.invoice_number}'
        if pay.remarks:
            description += f' - {pay.remarks}'

        entries.append({
            'date': pay.payment_date,
            # Purchases come before payments on the same day.
            'sort': (pay.payment_date, 1, pay.created_at, pay.pk),
            'type': 'PAYMENT',
            'reference': pay.reference_no,
            'description': description,
            'debit': pay.amount,
            'credit': ZERO,
            'purchase_id': pay.purchase_id,
            'payment_id': pay.pk,
        })

    entries.sort(key=lambda e: e['sort'])

    balance = opening
    total_debit = ZERO
    total_credit = ZERO

    for e in entries:
        balance += e['credit'] - e['debit']
        e['balance'] = balance
        total_debit += e['debit']
        total_credit += e['credit']

    totals = {
        'debit': total_debit,
        'credit': total_credit,
        'closing': balance,
    }

    return opening, entries, totals
