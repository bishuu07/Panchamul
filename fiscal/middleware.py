from django.db.utils import OperationalError, ProgrammingError

from .services import get_current_fiscal_year


class FiscalYearMiddleware:
    """Moves the system to the next fiscal year on the first request after
    the current year ends. The check is cached per process per day."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):

        try:
            get_current_fiscal_year()
        except (OperationalError, ProgrammingError):
            # Tables not migrated yet (e.g. while running migrate).
            pass

        return self.get_response(request)
