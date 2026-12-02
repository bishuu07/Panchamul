import csv
import re

from django.http import HttpResponse


def csv_response(name, header, rows):
    """CSV download that opens correctly in Excel (UTF-8 with BOM)."""

    safe = re.sub(r'[^A-Za-z0-9_.-]+', '_', str(name)).strip('_') or 'report'

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{safe}.csv"'
    response.write('﻿')

    writer = csv.writer(response)
    writer.writerow(header)

    for row in rows:
        writer.writerow(row)

    return response
