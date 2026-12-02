"""
Dealer receipt of a company dispatch.

When a dealer approves (or later corrects) a dispatch, every dispatched
unit must be accounted for as exactly one of:

    received  -> added to the dealer's stock, charged to the dealer
    wasted    -> lost in transit, company loss (stored as damaged_qty)
    leakage   -> lost in transit, company loss
    returned  -> sent back, added back to company stock

The dealer is charged ``received x rate`` only (the company bears transit
loss). The company is notified of every receipt and every correction.

Approval and edit both go through ``record_receipt`` so the stock,
charge and notification rules live in one place.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.urls import reverse
from django.utils import timezone

from accounts.utils import notify_company

from .stock import change_dealer_stock, change_product_stock


ZERO = Decimal('0')

FIELDS = ('received', 'wasted', 'leakage', 'returned')

# form field -> DispatchItem field
MODEL_FIELD = {
    'received': 'received_qty',
    'wasted': 'damaged_qty',
    'leakage': 'leakage_qty',
    'returned': 'returned_qty',
}


@dataclass
class ItemReceipt:
    item: object
    received: Decimal
    wasted: Decimal
    leakage: Decimal
    returned: Decimal

    @property
    def lost(self):
        return self.wasted + self.leakage


def parse_receipt(items, data):
    """Read and validate the posted quantities.

    Returns ``(receipts, errors)``. Accepts ``damaged_<id>`` as the old
    name for wasted so older forms keep working.
    """

    receipts = []
    errors = []

    for item in items:

        values = {}

        try:
            for name in FIELDS:
                raw = data.get(f'{name}_{item.id}')
                if raw is None and name == 'wasted':
                    raw = data.get(f'damaged_{item.id}')
                values[name] = Decimal((raw or '0').strip() or '0')
        except (InvalidOperation, AttributeError):
            errors.append(f'{item.product.name}: invalid quantity entered.')
            continue

        if any(v < 0 for v in values.values()):
            errors.append(f'{item.product.name}: quantities cannot be negative.')
            continue

        total = sum(values.values(), ZERO)

        if total != item.dispatched_qty:
            errors.append(
                f'{item.product.name}: dispatched {item.dispatched_qty}, but '
                f'received + wasted + leakage + returned = {total}.'
            )
            continue

        receipts.append(ItemReceipt(item=item, **values))

    return receipts, errors


def record_receipt(dispatch, receipts, user, remarks=None, is_edit=False):
    """Apply a dealer's receipt. Call inside ``transaction.atomic()``.

    Moves dealer and company stock by the *difference* from what was
    recorded before, so editing a receipt never double-counts. Raises
    ``InsufficientStock`` if stock would go negative (e.g. the dealer
    already sold goods they now say they didn't receive); the caller's
    transaction then rolls everything back.
    """

    dealer = dispatch.dealer
    today = timezone.localdate()

    changes = []

    for r in receipts:

        item = r.item

        old = {
            name: getattr(item, MODEL_FIELD[name]) or ZERO
            for name in FIELDS
        }

        new = {name: getattr(r, name) for name in FIELDS}

        if old != new:
            changes.append((item, old, new))

        received_diff = new['received'] - old['received']

        if received_diff:
            change_dealer_stock(dealer, item.product, received_diff)

        returned_diff = new['returned'] - old['returned']

        if returned_diff:
            change_product_stock(
                item.product,
                returned_diff,
                entry={
                    'date': today,
                    'txn_type': 'DISPATCH_RETURN',
                    'reference': (
                        f'Returned on dispatch {dispatch.dispatch_no} '
                        f'({dealer.name})'
                        + (' - corrected' if is_edit else '')
                    ),
                    'user': user,
                    'source': dispatch,
                    'is_reversal': returned_diff < 0,
                },
            )

        for name in FIELDS:
            setattr(item, MODEL_FIELD[name], new[name])

        item.save(update_fields=[MODEL_FIELD[n] for n in FIELDS])

    has_loss = any(r.lost or r.returned for r in receipts)

    dispatch.charged_amount = sum(
        (r.received * r.item.rate for r in receipts), ZERO
    )
    dispatch.status = 'PARTIAL' if has_loss else 'APPROVED'

    update_fields = ['charged_amount', 'status']

    if remarks is not None:
        dispatch.receipt_remarks = remarks.strip()
        update_fields.append('receipt_remarks')

    if not is_edit:
        dispatch.dealer_approved_by = user
        dispatch.approved_at = timezone.now()
        update_fields += ['dealer_approved_by', 'approved_at']

    dispatch.save(update_fields=update_fields)

    if not is_edit or changes:
        _notify(dispatch, receipts, changes, is_edit, has_loss)

    return dispatch


def receipt_summary(receipts):
    totals = {name: ZERO for name in FIELDS}
    loss_value = ZERO
    returned_value = ZERO

    for r in receipts:
        for name in FIELDS:
            totals[name] += getattr(r, name)
        loss_value += r.lost * r.item.rate
        returned_value += r.returned * r.item.rate

    return totals, loss_value, returned_value


def _fmt(value):
    value = Decimal(value).normalize()
    return f'{value:f}'


def _notify(dispatch, receipts, changes, is_edit, has_loss):

    totals, loss_value, returned_value = receipt_summary(receipts)

    lines = []

    if is_edit:
        lines.append('The dealer changed the receipt quantities:')
        for item, old, new in changes:
            diff = ', '.join(
                f'{name} {_fmt(old[name])} -> {_fmt(new[name])}'
                for name in FIELDS if old[name] != new[name]
            )
            lines.append(f'- {item.product.name}: {diff}')
    else:
        for r in receipts:
            parts = [f'received {_fmt(r.received)}']
            if r.wasted:
                parts.append(f'wasted {_fmt(r.wasted)}')
            if r.leakage:
                parts.append(f'leakage {_fmt(r.leakage)}')
            if r.returned:
                parts.append(f'returned {_fmt(r.returned)}')
            lines.append(
                f'- {r.item.product.name}: dispatched '
                f'{_fmt(r.item.dispatched_qty)}, ' + ', '.join(parts)
            )

    if totals['wasted'] or totals['leakage']:
        lines.append(
            f'Transit loss (company): wasted {_fmt(totals["wasted"])}, '
            f'leakage {_fmt(totals["leakage"])}, value Rs. {loss_value:.2f}.'
        )

    if totals['returned']:
        lines.append(
            f'Returned to company stock: {_fmt(totals["returned"])} units, '
            f'value Rs. {returned_value:.2f}.'
        )

    lines.append(f'Dealer charged: Rs. {dispatch.charged_amount:.2f}.')

    if dispatch.receipt_remarks:
        lines.append(f'Dealer remarks: {dispatch.receipt_remarks}')

    action = 'corrected the receipt of' if is_edit else 'approved'
    suffix = ' - with loss/returns' if has_loss else ''

    notify_company(
        kind='DISPATCH_EDIT' if is_edit else 'DISPATCH_RECEIPT',
        module='DISPATCH',
        title=f'{dispatch.dealer.name} {action} dispatch {dispatch.dispatch_no}{suffix}',
        message='\n'.join(lines),
        url=reverse('dispatch_detail', args=[dispatch.pk]),
        dealer=dispatch.dealer,
        needs_attention=has_loss or is_edit,
    )
