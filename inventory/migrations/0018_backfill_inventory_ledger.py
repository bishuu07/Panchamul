"""
Build InventoryLedger history from documents created before the ledger
existed, so stock reports work for past periods too.

Every purchase, issue, return, production, dispatch, dealer return, sale
and sales return becomes a dated ledger row. If an item's ledger total
still differs from its current stock (stock edited by hand, data from
before these documents existed), the difference is posted as an
"Opening Balance" row on the item's earliest date, so the ledger always
agrees with current stock.
"""

from collections import defaultdict
from decimal import Decimal

from django.db import migrations

ZERO = Decimal('0')


def backfill(apps, schema_editor):

    Ledger = apps.get_model('inventory', 'InventoryLedger')

    if Ledger.objects.exists():
        return

    get = apps.get_model
    rows = []

    def add(kind, item_id, day, txn, qty, ref, source, source_id, user_id=None):
        if not qty:
            return
        rows.append({
            'item_type': kind,
            'item_id': item_id,
            'date': day,
            'txn_type': txn,
            'qty': Decimal(qty),
            'reference': ref[:255],
            'source_model': source,
            'source_id': source_id,
            'user_id': user_id,
        })

    for i in get('inventory', 'RawMaterialPurchaseItem').objects.select_related('purchase', 'purchase__supplier'):
        p = i.purchase
        add('MATERIAL', i.raw_material_id, p.purchase_date, 'PURCHASE', i.quantity,
            f'Purchase {p.invoice_number} ({p.supplier.name})',
            'inventory.RawMaterialPurchaseItem', i.pk, p.created_by_id)

    for i in get('inventory', 'MaterialIssueItem').objects.select_related('issue'):
        add('MATERIAL', i.raw_material_id, i.issue.issue_date, 'ISSUE', -i.quantity,
            f'Material issue #{i.issue_id}', 'inventory.MaterialIssueItem', i.pk,
            i.issue.issued_by_id)

    for i in get('inventory', 'MaterialReturnItem').objects.select_related('material_return'):
        r = i.material_return
        add('MATERIAL', i.raw_material_id, r.return_date, 'MATERIAL_RETURN', i.quantity,
            f'Material return #{r.pk}', 'inventory.MaterialReturnItem', i.pk, r.created_by_id)

    for i in get('inventory', 'ProductionIssue').objects.all():
        add('MATERIAL', i.material_id, i.issue_date, 'ISSUE', -i.quantity,
            f'Production issue #{i.pk}', 'inventory.ProductionIssue', i.pk, i.issued_by_id)

    for i in get('inventory', 'ProductionReturn').objects.all():
        add('MATERIAL', i.material_id, i.return_date, 'MATERIAL_RETURN', i.quantity,
            f'Production return #{i.pk}', 'inventory.ProductionReturn', i.pk)

    for i in get('inventory', 'ProductionItem').objects.select_related('production'):
        p = i.production
        add('PRODUCT', i.product_id, p.production_date, 'PRODUCTION', i.quantity_produced,
            f'Production batch {p.batch_number}', 'inventory.ProductionItem', i.pk,
            p.created_by_id)

    for i in get('inventory', 'DispatchItem').objects.select_related('dispatch', 'dispatch__dealer'):
        d = i.dispatch
        add('PRODUCT', i.product_id, d.dispatch_date, 'DISPATCH', -i.dispatched_qty,
            f'Dispatch {d.dispatch_no} ({d.dealer.name})', 'inventory.Dispatch', d.pk,
            d.created_by_id)

    for i in get('dealers', 'DealerReturnItem').objects.select_related(
        'dealer_return', 'dealer_return__dealer'
    ):
        r = i.dealer_return
        add('PRODUCT', i.product_id, r.return_date, 'DEALER_RETURN', i.quantity,
            f'Dealer return {r.return_no} ({r.dealer.name})', 'dealers.DealerReturn', r.pk,
            r.created_by_id)

    for i in get('sales', 'SaleItem').objects.select_related('sale', 'sale__customer'):
        s = i.sale
        add('PRODUCT', i.product_id, s.sale_date, 'SALE',
            -(i.quantity + (i.bonus_quantity or ZERO)),
            f'Sale invoice {s.invoice_no} ({s.customer.name})', 'sales.Sale', s.pk,
            s.created_by_id)

    for i in get('sales', 'SalesReturnItem').objects.select_related('sales_return', 'sales_return__sale'):
        r = i.sales_return
        add('PRODUCT', i.product_id, r.return_date, 'SALE_RETURN', i.quantity,
            f'Sales return {r.return_no} (invoice {r.sale.invoice_no})', 'sales.SalesReturn',
            r.pk, r.created_by_id)

    # Reconcile with current stock through an opening balance row.
    totals = defaultdict(lambda: ZERO)
    first_date = {}

    for r in rows:
        key = (r['item_type'], r['item_id'])
        totals[key] += r['qty']
        if key not in first_date or r['date'] < first_date[key]:
            first_date[key] = r['date']

    for kind, model_name in (('MATERIAL', 'RawMaterial'), ('PRODUCT', 'Product')):
        for item in get('inventory', model_name).objects.all():
            key = (kind, item.pk)
            diff = item.current_stock - totals[key]
            if diff:
                day = first_date.get(key) or item.created_at.date()
                # Sorts before same-day documents (see ordering below).
                rows.append({
                    'item_type': kind, 'item_id': item.pk, 'date': day,
                    'txn_type': 'OPENING', 'qty': diff,
                    'reference': 'Opening balance (set when the stock ledger was introduced)',
                    'source_model': '', 'source_id': None, 'user_id': None,
                })

    rows.sort(key=lambda r: (r['date'], r['txn_type'] != 'OPENING'))

    balance = defaultdict(lambda: ZERO)
    objects = []

    for r in rows:
        key = (r['item_type'], r['item_id'])
        balance[key] += r['qty']
        objects.append(Ledger(
            item_type=r['item_type'],
            material_id=r['item_id'] if r['item_type'] == 'MATERIAL' else None,
            product_id=r['item_id'] if r['item_type'] == 'PRODUCT' else None,
            date=r['date'],
            txn_type=r['txn_type'],
            qty_in=r['qty'] if r['qty'] > 0 else ZERO,
            qty_out=-r['qty'] if r['qty'] < 0 else ZERO,
            balance_after=balance[key],
            reference=r['reference'],
            source_model=r['source_model'],
            source_id=r['source_id'],
            created_by_id=r['user_id'],
        ))

    Ledger.objects.bulk_create(objects, batch_size=500)


def clear(apps, schema_editor):
    apps.get_model('inventory', 'InventoryLedger').objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0017_stockadjustment_inventoryledger'),
        ('sales', '0009_alter_customerledger_bonus_quantity'),
        ('dealers', '0010_dealerreturn_dealerreturnitem'),
    ]

    operations = [
        migrations.RunPython(backfill, clear),
    ]
