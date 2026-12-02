from .models import FiscalYear
from .services import get_current_fiscal_year, selected_fiscal_year

COMPANY_ROLES = ('SUPER_ADMIN', 'COMPANY_STAFF')


def fiscal_year(request):

    user = getattr(request, 'user', None)

    if not (user and user.is_authenticated
            and (user.is_superuser or user.role in COMPANY_ROLES)):
        return {}

    current = get_current_fiscal_year()

    return {
        'current_fiscal_year': current,
        'selected_fiscal_year': selected_fiscal_year(request),
        'fiscal_year_choices': FiscalYear.objects.filter(
            start_date__lte=current.end_date
        ),
    }
