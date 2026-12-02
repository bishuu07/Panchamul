"""
Backups.

* Full backup   - a consistent copy of the whole database (SQLite online
                  backup API, so it is safe while the site is running).
* Fiscal year   - a .zip with every record dated inside one fiscal year,
                  plus master data (products, dealers, customers ...):
                    data.json        Django fixture, restorable with
                                     ``manage.py loaddata``
                    csv/*.csv        one spreadsheet per table
                    closing_stock.csv (closed years only)
                    README.txt

Files are written to settings.BACKUP_DIR, which is not web-served; they
are downloaded through a super-admin-only view.
"""

import csv
import io
import json
import sqlite3
import zipfile
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core import serializers
from django.db import connection, models
from django.utils import timezone

from .models import BackupRecord

# Apps whose data is backed up (framework tables are skipped).
BACKUP_APPS = (
    'accounts',
    'dealers',
    'inventory',
    'sales',
    'dealer_portal',
    'expenses',
    'branding',
    'website',
    'fiscal',
)

# Never written to the CSV files (still kept in data.json for restore).
CSV_EXCLUDED_FIELDS = {'password'}


def backup_dir():

    path = Path(getattr(settings, 'BACKUP_DIR', settings.BASE_DIR / 'backups'))
    path.mkdir(parents=True, exist_ok=True)

    return path


def _stamp():
    return timezone.localtime().strftime('%Y%m%d_%H%M%S')


def _unique_path(name):

    path = backup_dir() / name
    counter = 1

    while path.exists():
        path = backup_dir() / f'{path.stem}_{counter}{path.suffix}'
        counter += 1

    return path


def _record(kind, path, user=None, fiscal_year=None, note=''):

    return BackupRecord.objects.create(
        kind=kind,
        fiscal_year=fiscal_year,
        file_name=path.name,
        size=path.stat().st_size,
        note=note[:255],
        created_by=user if getattr(user, 'pk', None) else None,
    )


# ---------------------------------------------------------------------
# Full database
# ---------------------------------------------------------------------

def create_full_backup(user=None, note=''):

    if connection.vendor == 'sqlite':

        # SQLite's backup waits for open write transactions to finish, so
        # running it inside one would wait on itself forever.
        if connection.in_atomic_block:
            raise RuntimeError(
                'A full backup cannot run inside a database transaction.'
            )

        path = _unique_path(f'panchamul_full_{_stamp()}.sqlite3')

        # A separate connection copies only committed data.
        name = str(connection.settings_dict['NAME'])
        source = sqlite3.connect(name, uri=name.startswith('file:'), timeout=30)
        target = sqlite3.connect(str(path))
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()

    else:
        # Other databases: a complete Django fixture instead.
        path = _unique_path(f'panchamul_full_{_stamp()}.json')

        rows = []
        for model in _backup_models():
            rows.extend(model._default_manager.all())

        path.write_text(
            serializers.serialize('json', rows, indent=1),
            encoding='utf-8'
        )

    return _record('FULL', path, user=user, note=note or 'Manual full backup')


# ---------------------------------------------------------------------
# One fiscal year
# ---------------------------------------------------------------------

def _backup_models():

    for label in BACKUP_APPS:
        try:
            config = apps.get_app_config(label)
        except LookupError:
            continue
        yield from config.get_models()


def _date_lookup(model):
    """How to find a model's rows inside a date range.

    Returns (lookup, is_datetime) or None for master data. Checks, in
    order: the model's own DateField, a parent's DateField (for line
    items), then a created_at timestamp.
    """

    fields = model._meta.concrete_fields

    for field in fields:
        if isinstance(field, models.DateField) and not isinstance(
            field, models.DateTimeField
        ) and not field.null:
            return field.name, False

    for field in fields:

        if not isinstance(field, models.ForeignKey):
            continue

        parent = field.related_model

        if parent._meta.app_label not in BACKUP_APPS:
            continue

        if parent._meta.app_label in ('accounts',):
            continue

        for pfield in parent._meta.concrete_fields:
            if isinstance(pfield, models.DateField) and not isinstance(
                pfield, models.DateTimeField
            ) and not pfield.null:
                return f'{field.name}__{pfield.name}', False

    # Ledgers and logs are transactions even without a business date.
    if any(f.name == 'created_at' for f in fields) and _looks_transactional(model):
        return 'created_at', True

    return None


def _looks_transactional(model):

    name = model.__name__.lower()

    return any(
        word in name
        for word in ('ledger', 'log', 'movement', 'trip', 'adjustment')
    )


def _rows_for_year(model, fy):

    lookup = _date_lookup(model)
    qs = model._default_manager.all().order_by('pk')

    if lookup is None:
        return qs, False

    field, is_datetime = lookup

    if is_datetime:
        qs = qs.filter(**{
            f'{field}__date__gte': fy.start_date,
            f'{field}__date__lte': fy.end_date,
        })
    else:
        qs = qs.filter(**{
            f'{field}__gte': fy.start_date,
            f'{field}__lte': fy.end_date,
        })

    return qs, True


def _csv_bytes(model, rows):

    fields = [
        f for f in model._meta.concrete_fields
        if f.name not in CSV_EXCLUDED_FIELDS
    ]

    buffer = io.StringIO()
    writer = csv.writer(buffer)

    writer.writerow([f.attname for f in fields])

    for row in rows:
        writer.writerow([
            '' if getattr(row, f.attname) is None else getattr(row, f.attname)
            for f in fields
        ])

    # BOM so Excel opens Nepali text correctly.
    return ('﻿' + buffer.getvalue()).encode('utf-8')


def create_fiscal_year_backup(fy, user=None, note=''):

    path = _unique_path(f'panchamul_FY_{fy.name.replace("/", "-")}_{_stamp()}.zip')

    all_rows = []
    summary = []

    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:

        for model in _backup_models():

            rows, dated = _rows_for_year(model, fy)
            rows = list(rows)

            all_rows.extend(rows)

            label = f'{model._meta.app_label}_{model.__name__}'

            archive.writestr(f'csv/{label}.csv', _csv_bytes(model, rows))

            summary.append((
                model._meta.label,
                'fiscal year rows' if dated else 'master data (all rows)',
                len(rows),
            ))

        archive.writestr(
            'data.json',
            serializers.serialize('json', all_rows, indent=1)
        )

        if fy.is_closed:

            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(['type', 'dealer', 'item', 'unit', 'closing_qty'])

            for row in fy.closing_stock.all():
                writer.writerow([
                    row.get_item_type_display(),
                    row.dealer_name,
                    row.item_name,
                    row.unit,
                    row.quantity,
                ])

            archive.writestr(
                'closing_stock.csv',
                ('﻿' + buffer.getvalue()).encode('utf-8')
            )

        lines = [
            f'Panchamul ERP - backup of FY {fy.name}',
            f'Period: {fy.start_date} to {fy.end_date} ({fy.get_status_display()})',
            f'Created: {timezone.localtime():%Y-%m-%d %H:%M}',
            '',
            'data.json    - restore into an empty database with:',
            '               python manage.py loaddata data.json',
            'csv/         - one spreadsheet per table (opens in Excel)',
            '',
            'Tables:',
        ]
        lines += [f'  {label:40} {kind:24} {count:>7}' for label, kind, count in summary]

        archive.writestr('README.txt', '\n'.join(lines))

        archive.writestr(
            'manifest.json',
            json.dumps({
                'fiscal_year': fy.name,
                'start_date': str(fy.start_date),
                'end_date': str(fy.end_date),
                'status': fy.status,
                'tables': {label: count for label, _, count in summary},
            }, indent=2)
        )

    return _record(
        'FISCAL_YEAR',
        path,
        user=user,
        fiscal_year=fy,
        note=note or 'Manual fiscal year backup'
    )


def backup_file_path(record):
    """Absolute path of a backup, refusing anything outside BACKUP_DIR."""

    base = backup_dir().resolve()
    path = (base / record.file_name).resolve()

    if base not in path.parents:
        raise FileNotFoundError(record.file_name)

    return path
