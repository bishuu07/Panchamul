"""
All-or-nothing views.

Inside ``@atomic_view``, ``raise RollbackAndRender(template, context)`` to
abandon every write made so far in the request and show an error page.
The page is rendered after the rollback, outside the transaction, so
templates and context processors can still query the database.
"""

from functools import wraps

from django.db import transaction
from django.shortcuts import render


class RollbackAndRender(Exception):

    def __init__(self, template, context=None):
        super().__init__(template)
        self.template = template
        self.context = context or {}


def atomic_view(view_func):

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        try:
            with transaction.atomic():
                return view_func(request, *args, **kwargs)

        except RollbackAndRender as abort:
            return render(request, abort.template, abort.context)

    return wrapper
