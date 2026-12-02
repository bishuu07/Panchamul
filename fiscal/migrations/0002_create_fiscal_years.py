"""Create fiscal year rows from the earliest recorded stock movement up to
the current year, and mark the current one."""

from datetime import date

from django.db import migrations
from django.utils import timezone

from fiscal.calendar import bs_year_for, fiscal_year_bounds, fiscal_year_name


def create_years(apps, schema_editor):

    FiscalYear = apps.get_model('fiscal', 'FiscalYear')
    Ledger = apps.get_model('inventory', 'InventoryLedger')

    today = timezone.localdate()

    first = Ledger.objects.order_by('date').values_list('date', flat=True).first()
    first = min(first or today, today)

    for bs_year in range(bs_year_for(first), bs_year_for(today) + 1):

        start, end = fiscal_year_bounds(bs_year)

        FiscalYear.objects.get_or_create(
            bs_year=bs_year,
            defaults={
                'name': fiscal_year_name(bs_year),
                'start_date': start,
                'end_date': end,
            }
        )

    FiscalYear.objects.update(is_current=False)
    FiscalYear.objects.filter(
        start_date__lte=today, end_date__gte=today
    ).update(is_current=True)


class Migration(migrations.Migration):

    dependencies = [
        ('fiscal', '0001_initial'),
        ('inventory', '0018_backfill_inventory_ledger'),
    ]

    operations = [
        migrations.RunPython(create_years, migrations.RunPython.noop),
    ]
