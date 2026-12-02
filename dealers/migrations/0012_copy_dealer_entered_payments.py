"""Copy payments dealers entered in the portal (dealer_portal.CompanyPayment)
into dealers.DealerPayment as PENDING, so the company reviews them once.

The company never saw these payments before, so they are not confirmed
automatically. The original rows are left untouched.
"""

from django.db import migrations


METHOD_MAP = {
    'CASH': 'CASH',
    'BANK': 'BANK',
    'FONEPAY': 'FONEPAY',
    'CHEQUE': 'CHEQUE',
    'OTHER': 'OTHER',
}


def copy_forward(apps, schema_editor):

    CompanyPayment = apps.get_model('dealer_portal', 'CompanyPayment')
    DealerPayment = apps.get_model('dealers', 'DealerPayment')

    for old in CompanyPayment.objects.all():

        marker = f'[portal payment #{old.pk}]'

        if DealerPayment.objects.filter(remarks__contains=marker).exists():
            continue

        remarks = (old.remarks or '').strip()

        DealerPayment.objects.create(
            dealer_id=old.dealer_id,
            payment_date=old.payment_date,
            amount=old.amount,
            payment_mode=METHOD_MAP.get(old.payment_method, 'OTHER'),
            reference_no=old.reference_no,
            remarks=f'{remarks} {marker}'.strip(),
            created_by_id=old.created_by_id,
            status='PENDING',
            source='DEALER',
        )


def copy_backward(apps, schema_editor):

    DealerPayment = apps.get_model('dealers', 'DealerPayment')

    DealerPayment.objects.filter(
        source='DEALER',
        remarks__contains='[portal payment #',
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('dealers', '0011_unified_dealer_payments'),
        ('dealer_portal', '0018_companypayment_dealercompanyledger'),
    ]

    operations = [
        migrations.RunPython(copy_forward, copy_backward),
    ]
