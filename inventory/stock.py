"""
Single place where stock quantities change.

Every change is an atomic SQL ``UPDATE ... SET qty = qty + delta``, so two
requests touching the same row can't overwrite each other's result.
Decreases are conditional (``WHERE qty >= amount``): if stock is not
available, nothing changes and ``InsufficientStock`` is raised. Call these
inside ``transaction.atomic()`` so the exception rolls back the rest of the
request's writes too.

Company stock changes (raw materials and finished products) also write an
``InventoryLedger`` row when an ``entry`` dict is passed:

    entry = {'date': ..., 'txn_type': 'SALE', 'reference': 'Invoice 12',
             'user': request.user, 'source': sale_item}

A change dated inside a closed fiscal year raises ``ClosedPeriod`` (a
subclass of ``InsufficientStock``, so existing error handling shows it).
"""

from decimal import Decimal

from django.db.models import F
from django.utils import timezone


class InsufficientStock(Exception):
    pass


class ClosedPeriod(InsufficientStock):
    pass


def _check_period(entry):

    from fiscal.services import closed_year_for

    fy = closed_year_for(entry.get('date'))

    if fy:
        raise ClosedPeriod(
            f'FY {fy.name} is closed; stock dated {entry["date"]} '
            f'cannot be changed.'
        )


def _post_ledger(item_type, item, delta, entry):

    from .models import InventoryLedger

    source = entry.get('source')
    user = entry.get('user')

    InventoryLedger.objects.create(
        item_type=item_type,
        material=item if item_type == 'MATERIAL' else None,
        product=item if item_type == 'PRODUCT' else None,
        date=entry.get('date') or timezone.localdate(),
        txn_type=entry.get('txn_type') or 'OTHER',
        qty_in=delta if delta > 0 else Decimal('0'),
        qty_out=-delta if delta < 0 else Decimal('0'),
        balance_after=item.current_stock,
        reference=(entry.get('reference') or '')[:255],
        source_model=source._meta.label if source is not None else '',
        source_id=source.pk if source is not None else None,
        is_reversal=bool(entry.get('is_reversal')),
        created_by=user if getattr(user, 'pk', None) else None,
    )


def _change(model, lookup, field, delta, label, allow_negative, extra=None):

    delta = Decimal(delta)

    if delta == 0:
        return

    qs = model.objects.filter(**lookup)

    if delta < 0 and not allow_negative:
        qs = qs.filter(**{f'{field}__gte': -delta})

    values = {field: F(field) + delta}
    values.update(extra or {})

    if qs.update(**values) == 0:

        row = model.objects.filter(**lookup).values_list(field, flat=True).first()

        available = row if row is not None else Decimal('0')

        raise InsufficientStock(
            f'Not enough stock for {label}. '
            f'Available: {available}, Required: {-delta}'
        )


def change_material_stock(material, delta, allow_negative=False, entry=None):

    from .models import RawMaterial

    entry = entry or {}
    _check_period(entry)

    _change(
        RawMaterial,
        {'pk': material.pk},
        'current_stock',
        delta,
        material.name,
        allow_negative,
    )

    material.refresh_from_db(fields=['current_stock'])

    if Decimal(delta) != 0:
        _post_ledger('MATERIAL', material, Decimal(delta), entry)


def change_product_stock(product, delta, allow_negative=False, entry=None):

    from .models import Product

    entry = entry or {}
    _check_period(entry)

    _change(
        Product,
        {'pk': product.pk},
        'current_stock',
        delta,
        product.name,
        allow_negative,
    )

    product.refresh_from_db(fields=['current_stock'])

    if Decimal(delta) != 0:
        _post_ledger('PRODUCT', product, Decimal(delta), entry)


def change_dealer_stock(dealer, product, delta, allow_negative=False):

    from .models import DealerStock

    delta = Decimal(delta)

    if delta == 0:
        return

    if delta > 0 or allow_negative:
        DealerStock.objects.get_or_create(
            dealer=dealer,
            product=product,
            defaults={'quantity': Decimal('0')},
        )

    _change(
        DealerStock,
        {'dealer': dealer, 'product': product},
        'quantity',
        delta,
        product.name,
        allow_negative,
        extra={'updated_at': timezone.now()},
    )
