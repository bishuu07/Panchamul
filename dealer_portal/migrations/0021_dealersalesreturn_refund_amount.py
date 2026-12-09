from django.db import migrations, models


def backfill_refunds(apps, schema_editor):
    """Old returns did not record the refund. Best guess: cash came back
    only up to what had been paid on that sale."""

    DealerSalesReturn = apps.get_model('dealer_portal', 'DealerSalesReturn')

    for r in DealerSalesReturn.objects.select_related('sale'):
        r.refund_amount = min(r.total_return_amount, r.sale.paid_amount)
        r.save(update_fields=['refund_amount'])


class Migration(migrations.Migration):

    dependencies = [
        ('dealer_portal', '0020_dailyreportlog'),
    ]

    operations = [
        migrations.AddField(
            model_name='dealersalesreturn',
            name='refund_amount',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=12),
        ),
        migrations.RunPython(backfill_refunds, migrations.RunPython.noop),
    ]
