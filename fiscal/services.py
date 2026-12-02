"""
Fiscal year bookkeeping: finding the current year, moving to the next one
when a year ends, closing a year, and resolving the year a page shows.
"""

import logging
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .calendar import bs_year_for, fiscal_year_bounds, fiscal_year_name
from .models import ClosingStock, FiscalYear

log = logging.getLogger(__name__)

SESSION_KEY = 'fiscal_year_id'

# Day on which this process last confirmed the current fiscal year.
_checked_on = None


def get_or_create_fiscal_year(bs_year):

    start, end = fiscal_year_bounds(bs_year)

    fy, _ = FiscalYear.objects.get_or_create(
        bs_year=bs_year,
        defaults={
            'name': fiscal_year_name(bs_year),
            'start_date': start,
            'end_date': end,
        }
    )

    return fy


def fiscal_year_for_date(day):
    """The FiscalYear row containing ``day`` (created if missing)."""

    fy = FiscalYear.objects.filter(
        start_date__lte=day,
        end_date__gte=day
    ).first()

    return fy or get_or_create_fiscal_year(bs_year_for(day))


def get_current_fiscal_year(today=None):
    """Return the current fiscal year, rolling over to a new one if the
    previous year has ended. Safe to call on every request."""

    global _checked_on

    today = today or timezone.localdate()

    current = FiscalYear.objects.filter(is_current=True).first()

    if current and current.contains(today) and _checked_on == today:
        return current

    if current is None or not current.contains(today):
        current = _switch_current_year(today, previous=current)

    _checked_on = today

    return current


def _switch_current_year(today, previous):

    with transaction.atomic():

        new = fiscal_year_for_date(today)

        FiscalYear.objects.exclude(pk=new.pk).filter(
            is_current=True
        ).update(is_current=False)

        if not new.is_current:
            new.is_current = True
            new.save(update_fields=['is_current'])

    if previous and previous.pk != new.pk:

        log.info('Fiscal year moved from %s to %s', previous, new)

        # Keep a copy of the year that just ended. The year stays OPEN so
        # late entries can still be posted until it is closed manually.
        from .backup import create_fiscal_year_backup

        try:
            create_fiscal_year_backup(
                previous,
                note='Automatic backup at fiscal year change'
            )
        except Exception:
            log.exception('Automatic backup of %s failed', previous)

    return new


def reset_cache():
    global _checked_on
    _checked_on = None


# ---------------------------------------------------------------------
# Locking closed years
# ---------------------------------------------------------------------

def closed_year_for(day):

    if not day:
        return None

    return FiscalYear.objects.filter(
        status='CLOSED',
        start_date__lte=day,
        end_date__gte=day
    ).first()


def assert_date_open(day):
    """Raise ValidationError if ``day`` falls in a closed fiscal year."""

    fy = closed_year_for(day)

    if fy:
        raise ValidationError(
            f'FY {fy.name} is closed. Entries dated between '
            f'{fy.start_date} and {fy.end_date} are locked.'
        )


# ---------------------------------------------------------------------
# Closing a year
# ---------------------------------------------------------------------

def close_fiscal_year(fy, user=None, today=None):
    """Lock a finished fiscal year, record its closing stock and back it up."""

    from inventory.ledger import balances_as_of
    from inventory.models import DealerStock

    today = today or timezone.localdate()

    if fy.is_closed:
        raise ValidationError(f'FY {fy.name} is already closed.')

    if fy.end_date >= today:
        raise ValidationError(
            f'FY {fy.name} has not ended yet (ends {fy.end_date}).'
        )

    earlier_open = FiscalYear.objects.filter(
        status='OPEN',
        end_date__lt=fy.start_date
    ).order_by('start_date').first()

    if earlier_open:
        raise ValidationError(
            f'Close FY {earlier_open.name} first; years are closed in order.'
        )

    with transaction.atomic():

        fy.closing_stock.all().delete()

        rows = []

        for kind, item, qty in balances_as_of(fy.end_date):

            rows.append(ClosingStock(
                fiscal_year=fy,
                item_type=kind,
                material=item if kind == 'MATERIAL' else None,
                product=item if kind == 'PRODUCT' else None,
                item_name=item.name,
                unit=item.get_unit_display(),
                quantity=qty,
            ))

        # Dealer stock has no dated history, so its snapshot is the
        # quantity on hand when the year is closed.
        for stock in DealerStock.objects.select_related('dealer', 'product'):

            rows.append(ClosingStock(
                fiscal_year=fy,
                item_type='DEALER',
                product=stock.product,
                dealer=stock.dealer,
                item_name=stock.product.name,
                dealer_name=stock.dealer.name,
                unit=stock.product.get_unit_display(),
                quantity=stock.quantity,
            ))

        ClosingStock.objects.bulk_create(rows)

        fy.status = 'CLOSED'
        fy.closed_at = timezone.now()
        fy.closed_by = user
        fy.save(update_fields=['status', 'closed_at', 'closed_by'])

    from .backup import create_fiscal_year_backup, create_full_backup

    create_fiscal_year_backup(fy, user=user, note='Backup at year closing')
    create_full_backup(user=user, note=f'Full backup at closing of FY {fy.name}')

    return fy


def reopen_fiscal_year(fy):

    later_closed = FiscalYear.objects.filter(
        status='CLOSED',
        start_date__gt=fy.end_date
    ).exists()

    if later_closed:
        raise ValidationError(
            'A later fiscal year is closed. Reopen that one first.'
        )

    fy.status = 'OPEN'
    fy.closed_at = None
    fy.closed_by = None
    fy.save(update_fields=['status', 'closed_at', 'closed_by'])

    return fy


# ---------------------------------------------------------------------
# Which year / date range a page shows
# ---------------------------------------------------------------------

def selected_fiscal_year(request):
    """The year chosen in the top-bar switcher (defaults to current)."""

    fy_id = request.session.get(SESSION_KEY)

    if fy_id:
        fy = FiscalYear.objects.filter(pk=fy_id).first()
        if fy:
            return fy

    return get_current_fiscal_year()


def _parse_date(text):

    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def report_period(request):
    """(fiscal_year, date_from, date_to) for a list or report page.

    ``?from=YYYY-MM-DD&to=YYYY-MM-DD`` override the selected fiscal year.
    """

    fy = selected_fiscal_year(request)

    date_from = _parse_date(request.GET.get('from')) or fy.start_date
    date_to = _parse_date(request.GET.get('to')) or fy.end_date

    if date_from > date_to:
        date_from, date_to = date_to, date_from

    return fy, date_from, date_to
