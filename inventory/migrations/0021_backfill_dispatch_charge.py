"""Set Dispatch.charged_amount for dispatches already approved.

* Dispatches approved before receipt quantities were tracked have every
  item at received = wasted = returned = 0. They were stocked and charged
  in full, so they are treated as fully received.
* Every approved/partial dispatch is then charged received x rate.

Company stock is not changed here: goods marked "returned" on old
dispatches were never added back, and that is reported separately.
"""

from decimal import Decimal

from django.db import migrations


def forward(apps, schema_editor):

    Dispatch = apps.get_model('inventory', 'Dispatch')
    DispatchItem = apps.get_model('inventory', 'DispatchItem')

    for dispatch in Dispatch.objects.filter(status__in=('APPROVED', 'PARTIAL')):

        items = list(DispatchItem.objects.filter(dispatch=dispatch))

        untracked = all(
            (i.received_qty or 0) == 0
            and (i.damaged_qty or 0) == 0
            and (i.returned_qty or 0) == 0
            for i in items
        )

        if untracked:
            for i in items:
                i.received_qty = i.dispatched_qty
                i.save(update_fields=['received_qty'])

        dispatch.charged_amount = sum(
            (i.received_qty * i.rate for i in items), Decimal('0')
        )
        dispatch.save(update_fields=['charged_amount'])


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0020_dispatch_receipt_tracking'),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
