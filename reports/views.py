"""Inventory reports. Every report covers the fiscal year chosen in the top
bar unless ?from= / ?to= narrow it, and offers ?export=csv."""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, F, Sum
from django.shortcuts import render

from accounts.decorators import company_required
from dealers.models import Dealer
from fiscal.services import report_period
from inventory.ledger import stock_summary as build_stock_summary
from inventory.models import (
    DealerStock,
    DispatchItem,
    MaterialIssueItem,
    MaterialReturnItem,
    Product,
    ProductionItem,
    RawMaterial,
    RawMaterialPurchaseItem,
)

from .exports import csv_response

ZERO = Decimal('0')


def _period_context(request):

    fy, date_from, date_to = report_period(request)

    return {
        'fy': fy,
        'date_from': date_from,
        'date_to': date_to,
        'period': (date_from, date_to),
    }


def _wants_csv(request):
    return request.GET.get('export') == 'csv'


@company_required('REPORT', 'can_view')
def index(request):

    return render(request, 'reports/index.html', _period_context(request))


# ---------------------------------------------------------------------
# Stock summary (opening / in / out / closing)
# ---------------------------------------------------------------------

@company_required('REPORT', 'can_view')
def stock_summary(request):

    ctx = _period_context(request)

    item_type = request.GET.get('type', 'PRODUCT')
    if item_type not in ('PRODUCT', 'MATERIAL'):
        item_type = 'PRODUCT'

    data = build_stock_summary(item_type, ctx['date_from'], ctx['date_to'])

    if _wants_csv(request):

        header = (
            ['Item', 'Unit', 'Opening']
            + data['in_labels'] + data['out_labels']
            + ['Adjustment', 'Closing', 'Minimum']
        )

        rows = [
            [r['item'].name, r['item'].unit, r['opening'], *r['ins'], *r['outs'],
             r['adjustment'], r['closing'], r['item'].minimum_stock]
            for r in data['rows']
        ]

        return csv_response(
            f'stock_summary_{item_type.lower()}_{ctx["date_from"]}_{ctx["date_to"]}',
            header, rows
        )

    ctx.update(data)
    ctx['item_type'] = item_type
    ctx['col_count'] = 5 + len(data['in_labels']) + len(data['out_labels'])

    return render(request, 'reports/stock_summary.html', ctx)


# ---------------------------------------------------------------------
# Purchases
# ---------------------------------------------------------------------

@company_required('REPORT', 'can_view')
def purchase_report(request):

    ctx = _period_context(request)

    items = RawMaterialPurchaseItem.objects.filter(
        purchase__purchase_date__gte=ctx['date_from'],
        purchase__purchase_date__lte=ctx['date_to'],
    )

    supplier_id = request.GET.get('supplier')
    if supplier_id and supplier_id.isdigit():
        items = items.filter(purchase__supplier_id=supplier_id)

    by_material = list(
        # Non-stock bill lines (food etc.) have no material; they are
        # grouped by their description instead.
        items.values('raw_material__name', 'raw_material__unit', 'description')
        .annotate(qty=Sum('quantity'), amount=Sum('amount'), lines=Count('id'))
        .order_by('raw_material__name', 'description')
    )

    for row in by_material:
        row['avg_rate'] = (row['amount'] / row['qty']) if row['qty'] else ZERO
        row['non_stock'] = row['raw_material__name'] is None
        if row['non_stock']:
            row['raw_material__name'] = row['description']
            row['raw_material__unit'] = ''

    by_supplier = list(
        items.values('purchase__supplier__name')
        .annotate(amount=Sum('amount'), bills=Count('purchase', distinct=True))
        .order_by('-amount')
    )

    if _wants_csv(request):
        return csv_response(
            f'purchase_report_{ctx["date_from"]}_{ctx["date_to"]}',
            ['Material', 'Unit', 'Quantity', 'Amount', 'Average rate', 'Lines', 'Stock item'],
            [[r['raw_material__name'], r['raw_material__unit'], r['qty'], r['amount'],
              round(r['avg_rate'], 2), r['lines'], 'No' if r['non_stock'] else 'Yes']
             for r in by_material],
        )

    from inventory.models import Supplier

    ctx.update({
        'by_material': by_material,
        'by_supplier': by_supplier,
        'total_amount': sum((r['amount'] or ZERO for r in by_material), ZERO),
        'suppliers': Supplier.objects.order_by('name'),
        'supplier_id': supplier_id or '',
    })

    return render(request, 'reports/purchase_report.html', ctx)


# ---------------------------------------------------------------------
# Production & material consumption
# ---------------------------------------------------------------------

@company_required('REPORT', 'can_view')
def production_report(request):

    ctx = _period_context(request)
    d1, d2 = ctx['date_from'], ctx['date_to']

    output = list(
        ProductionItem.objects
        .filter(production__production_date__gte=d1, production__production_date__lte=d2)
        .values('product__name', 'product__unit')
        .annotate(
            produced=Sum('quantity_produced'),
            wasted=Sum('quantity_wasted'),
            batches=Count('production', distinct=True),
        )
        .order_by('product__name')
    )

    for row in output:
        total = (row['produced'] or ZERO) + (row['wasted'] or ZERO)
        row['waste_pct'] = (row['wasted'] / total * 100) if total else ZERO

    issued = dict(
        MaterialIssueItem.objects
        .filter(issue__issue_date__gte=d1, issue__issue_date__lte=d2)
        .values_list('raw_material_id')
        .annotate(q=Sum('quantity'))
    )

    returned = dict(
        MaterialReturnItem.objects
        .filter(material_return__return_date__gte=d1, material_return__return_date__lte=d2)
        .values_list('raw_material_id')
        .annotate(q=Sum('quantity'))
    )

    consumption = []

    for material in RawMaterial.objects.filter(pk__in=set(issued) | set(returned)).order_by('name'):
        i = issued.get(material.pk, ZERO)
        r = returned.get(material.pk, ZERO)
        consumption.append({
            'material': material,
            'issued': i,
            'returned': r,
            'consumed': i - r,
        })

    if _wants_csv(request):
        rows = [['PRODUCTION OUTPUT']]
        rows += [[o['product__name'], o['product__unit'], o['produced'], o['wasted'],
                  round(o['waste_pct'], 2), o['batches']] for o in output]
        rows += [[], ['MATERIAL CONSUMPTION'], ['Material', 'Unit', 'Issued', 'Returned', 'Consumed']]
        rows += [[c['material'].name, c['material'].unit, c['issued'], c['returned'],
                  c['consumed']] for c in consumption]
        return csv_response(
            f'production_report_{d1}_{d2}',
            ['Product', 'Unit', 'Produced', 'Wasted', 'Waste %', 'Batches'],
            rows,
        )

    ctx.update({'output': output, 'consumption': consumption})

    return render(request, 'reports/production_report.html', ctx)


# ---------------------------------------------------------------------
# Dispatch to dealers
# ---------------------------------------------------------------------

@company_required('REPORT', 'can_view')
def dispatch_report(request):

    ctx = _period_context(request)

    items = DispatchItem.objects.filter(
        dispatch__dispatch_date__gte=ctx['date_from'],
        dispatch__dispatch_date__lte=ctx['date_to'],
    )

    dealer_id = request.GET.get('dealer')
    if dealer_id and dealer_id.isdigit():
        items = items.filter(dispatch__dealer_id=dealer_id)

    by_dealer = list(
        items.values('dispatch__dealer__name')
        .annotate(
            dispatches=Count('dispatch', distinct=True),
            qty=Sum('dispatched_qty'),
            received=Sum('received_qty'),
            damaged=Sum('damaged_qty'),
            amount=Sum('amount'),
        )
        .order_by('-amount')
    )

    by_product = list(
        items.values('product__name', 'product__unit')
        .annotate(qty=Sum('dispatched_qty'), amount=Sum('amount'))
        .order_by('product__name')
    )

    pending = (
        items.filter(dispatch__status='PENDING')
        .values('dispatch').distinct().count()
    )

    if _wants_csv(request):
        return csv_response(
            f'dispatch_report_{ctx["date_from"]}_{ctx["date_to"]}',
            ['Dealer', 'Dispatches', 'Qty dispatched', 'Qty received', 'Qty damaged', 'Amount'],
            [[r['dispatch__dealer__name'], r['dispatches'], r['qty'], r['received'],
              r['damaged'], r['amount']] for r in by_dealer],
        )

    ctx.update({
        'by_dealer': by_dealer,
        'by_product': by_product,
        'pending': pending,
        'total_amount': sum((r['amount'] or ZERO for r in by_dealer), ZERO),
        'dealers': Dealer.objects.order_by('name'),
        'dealer_id': dealer_id or '',
    })

    return render(request, 'reports/dispatch_report.html', ctx)


# ---------------------------------------------------------------------
# Current position
# ---------------------------------------------------------------------

@company_required('REPORT', 'can_view')
def low_stock(request):

    materials = RawMaterial.objects.filter(
        is_active=True, current_stock__lte=F('minimum_stock')
    ).annotate(shortfall=F('minimum_stock') - F('current_stock')).order_by('name')

    products = Product.objects.filter(
        is_active=True, current_stock__lte=F('minimum_stock')
    ).annotate(shortfall=F('minimum_stock') - F('current_stock')).order_by('name')

    if _wants_csv(request):
        rows = [['Raw material', m.name, m.unit, m.current_stock, m.minimum_stock,
                 m.shortfall] for m in materials]
        rows += [['Product', p.name, p.unit, p.current_stock, p.minimum_stock,
                  p.shortfall] for p in products]
        return csv_response(
            'low_stock',
            ['Type', 'Item', 'Unit', 'Current', 'Minimum', 'Shortfall'],
            rows,
        )

    return render(request, 'reports/low_stock.html', {
        'materials': materials,
        'products': products,
    })


@company_required('REPORT', 'can_view')
def dealer_stock(request):

    products = list(Product.objects.filter(is_active=True).order_by('name'))

    matrix = defaultdict(dict)
    dealers = {}

    for s in DealerStock.objects.select_related('dealer', 'product'):
        dealers[s.dealer_id] = s.dealer
        matrix[s.dealer_id][s.product_id] = s.quantity

    rows = [
        {
            'dealer': dealer,
            'cells': [matrix[dealer.pk].get(p.pk, ZERO) for p in products],
            'total': sum(matrix[dealer.pk].values(), ZERO),
        }
        for dealer in sorted(dealers.values(), key=lambda d: d.name)
    ]

    totals = [sum((r['cells'][i] for r in rows), ZERO) for i in range(len(products))]

    if _wants_csv(request):
        return csv_response(
            'dealer_stock',
            ['Dealer'] + [p.name for p in products] + ['Total'],
            [[r['dealer'].name, *r['cells'], r['total']] for r in rows]
            + [['TOTAL', *totals, sum(totals, ZERO)]],
        )

    return render(request, 'reports/dealer_stock.html', {
        'products': products,
        'rows': rows,
        'totals': totals,
        'grand_total': sum(totals, ZERO),
    })
