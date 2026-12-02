"""
Read-side helpers over InventoryLedger: balances at a date, period stock
summaries and per-item ledgers with running balances.
"""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Q, Sum

from .models import InventoryLedger, Product, RawMaterial

ZERO = Decimal('0')

ITEM_MODELS = {
    'MATERIAL': RawMaterial,
    'PRODUCT': Product,
}

FK = {
    'MATERIAL': 'material_id',
    'PRODUCT': 'product_id',
}

# Ledger types shown as their own columns in the stock summary.
IN_TYPES = {
    'MATERIAL': ('PURCHASE', 'MATERIAL_RETURN'),
    'PRODUCT': ('PRODUCTION', 'DEALER_RETURN', 'SALE_RETURN'),
}
OUT_TYPES = {
    'MATERIAL': ('ISSUE',),
    'PRODUCT': ('DISPATCH', 'SALE'),
}


def _net_by_item(item_type, **filters):

    rows = (
        InventoryLedger.objects
        .filter(item_type=item_type, **filters)
        .values(FK[item_type])
        .annotate(qin=Sum('qty_in'), qout=Sum('qty_out'))
    )

    return {
        r[FK[item_type]]: (r['qin'] or ZERO) - (r['qout'] or ZERO)
        for r in rows
    }


def balances_as_of(day):
    """Yield (item_type, item, quantity on hand at end of ``day``)."""

    for item_type, model in ITEM_MODELS.items():

        net = _net_by_item(item_type, date__lte=day)

        for item in model.objects.order_by('name'):
            yield item_type, item, net.get(item.pk, ZERO)


def stock_summary(item_type, date_from, date_to, include_inactive=False):
    """Opening, movements by type, and closing per item for a period."""

    model = ITEM_MODELS[item_type]
    fk = FK[item_type]

    opening = _net_by_item(item_type, date__lt=date_from)

    movements = defaultdict(lambda: defaultdict(lambda: ZERO))

    rows = (
        InventoryLedger.objects
        .filter(item_type=item_type, date__gte=date_from, date__lte=date_to)
        .values(fk, 'txn_type')
        .annotate(qin=Sum('qty_in'), qout=Sum('qty_out'))
    )

    for r in rows:
        movements[r[fk]][r['txn_type']] += (r['qin'] or ZERO) - (r['qout'] or ZERO)

    in_types = IN_TYPES[item_type]
    out_types = OUT_TYPES[item_type]

    items = model.objects.order_by('name')

    if not include_inactive:
        items = items.filter(
            Q(is_active=True) | Q(pk__in=list(movements)) | Q(pk__in=[
                pk for pk, qty in opening.items() if qty
            ])
        )

    result = []
    totals = defaultdict(lambda: ZERO)

    for item in items:

        moves = movements.get(item.pk, {})
        open_qty = opening.get(item.pk, ZERO)

        ins = {t: moves.get(t, ZERO) for t in in_types}
        outs = {t: -moves.get(t, ZERO) for t in out_types}
        adjustment = moves.get('ADJUSTMENT', ZERO) + moves.get('OTHER', ZERO) \
            + moves.get('OPENING', ZERO)

        closing = open_qty + sum(moves.values(), ZERO)

        row = {
            'item': item,
            'opening': open_qty,
            'ins': [ins[t] for t in in_types],
            'outs': [outs[t] for t in out_types],
            'total_in': sum(ins.values(), ZERO),
            'total_out': sum(outs.values(), ZERO),
            'adjustment': adjustment,
            'closing': closing,
            'low': closing <= item.minimum_stock,
        }

        result.append(row)

        totals['opening'] += open_qty
        totals['total_in'] += row['total_in']
        totals['total_out'] += row['total_out']
        totals['adjustment'] += adjustment
        totals['closing'] += closing

    labels = dict(InventoryLedger.TXN_TYPES)

    return {
        'rows': result,
        'totals': dict(totals),
        'in_labels': [labels[t] for t in in_types],
        'out_labels': [labels[t] for t in out_types],
    }


def item_ledger(item_type, item, date_from, date_to):
    """Opening balance and rows with a running balance for one item."""

    lookup = {FK[item_type]: item.pk, 'item_type': item_type}

    agg = InventoryLedger.objects.filter(
        date__lt=date_from, **lookup
    ).aggregate(qin=Sum('qty_in'), qout=Sum('qty_out'))

    opening = (agg['qin'] or ZERO) - (agg['qout'] or ZERO)

    rows = list(
        InventoryLedger.objects
        .filter(date__gte=date_from, date__lte=date_to, **lookup)
        .select_related('created_by')
        .order_by('date', 'id')
    )

    balance = opening
    total_in = total_out = ZERO

    for row in rows:
        balance += row.qty_in - row.qty_out
        row.running_balance = balance
        total_in += row.qty_in
        total_out += row.qty_out

    return {
        'opening': opening,
        'rows': rows,
        'closing': balance,
        'total_in': total_in,
        'total_out': total_out,
    }


def reconciliation():
    """Items whose current stock differs from their ledger total.

    Should always be empty; a row here means stock was changed outside
    the stock helpers (e.g. edited in Django admin).
    """

    problems = []

    for item_type, model in ITEM_MODELS.items():

        net = _net_by_item(item_type)

        for item in model.objects.order_by('name'):

            ledger_qty = net.get(item.pk, ZERO)

            if ledger_qty != item.current_stock:
                problems.append({
                    'item_type': item_type,
                    'item': item,
                    'ledger_qty': ledger_qty,
                    'current_stock': item.current_stock,
                    'difference': item.current_stock - ledger_qty,
                })

    return problems
