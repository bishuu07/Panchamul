from datetime import date
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.decorators import (
    company_required,
    dealer_required,
    super_admin_required,
)
from accounts.models import ModulePermission, User
from dealer_portal.models import (
    DealerCustomer,
    DealerCustomerLedger,
    DealerCustomerPayment,
    DealerSale,
    DealerSalesReturn,
    DealerSponsor,
    DealerVehicle,
    VehicleDispatch,
    VehicleDispatchSale,
    VehicleTripItem,
)
from dealers import ledger as dealer_ledger_service
from .dealer_metrics import dealer_metrics, dealer_stock_rows
from dealers.models import Dealer, DealerProfile
from fiscal.services import report_period
from inventory.models import (
    DealerStock,
    Product,
    Production,
    RawMaterial,
    RawMaterialPurchase,
    Supplier,
)
from sales.models import Customer, Sale


@super_admin_required
def super_dashboard(request):

    # -------------------------
    # Totals
    # -------------------------

    fy, date_from, date_to = report_period(request)

    # Direct company sales in the selected fiscal year / date range.
    total_sales = (
        Sale.objects.filter(sale_date__range=(date_from, date_to))
        .aggregate(total=Sum("total_amount"))["total"]
        or Decimal("0")
    )


    dealer_balances = {
        d.pk: d for d in dealer_ledger_service.dealer_balances()
    }

    dealer_outstanding = sum(
        (d.balance for d in dealer_balances.values()), Decimal("0")
    )

    total_payments = sum(
        (d.paid for d in dealer_balances.values()), Decimal("0")
    )

    # -------------------------
    # Dealer Summary (selected fiscal year / date range)
    # -------------------------

    dealers = list(Dealer.objects.order_by('name'))

    metrics = dealer_metrics(dealers, date_from, date_to)

    dealer_summary = [
        {'dealer': d, **metrics[d.pk]} for d in dealers
    ]

    summary_totals = {
        key: sum((row[key] for row in dealer_summary), Decimal('0'))
        for key in ('counter_sales', 'vehicle_sales', 'total_sales',
                    'outstanding', 'stock_value', 'customer_due')
    }

    context = {

        # Dealers

        "total_dealers":
            Dealer.objects.count(),

        "total_company_staff":
            User.objects.filter(
                role="COMPANY_STAFF"
            ).count(),

        "total_dealer_staff":
            User.objects.filter(
                role="DEALER_STAFF"
            ).count(),

        "total_vehicles":
            DealerVehicle.objects.count(),

        # Master Data

        "total_products":
            Product.objects.count(),

        "total_customers":
            Customer.objects.count(),

        "total_suppliers":
            Supplier.objects.count(),

        "total_employees":
            User.objects.count(),

        # Business

        "company_sales":
            total_sales,

        # "vehicle_sales":
        #     vehicle_sales,

        "dealer_outstanding":
            dealer_outstanding,

        "total_payments":
            total_payments,

        # Inventory

        "total_raw_materials":
            RawMaterial.objects.count(),

        "total_finished_products":
            Product.objects.count(),

        "total_production":
            Production.objects.count(),

        "total_purchases":
            RawMaterialPurchase.objects.count(),

        # Dealer Table

        "dealer_summary":
            dealer_summary,

        "summary_totals":
            summary_totals,

        "period":
            (date_from, date_to),

    }

    return render(
        request,
        "dashboard/super_admin/dashboard.html",
        context,
    )


@dealer_required('REPORT', 'can_view')
def dealer_dashboard(request):

    from inventory.models import Dispatch

    from .dealer_metrics import customer_receivables
    from .dealer_sales import range_bounds, sales_series, today_figures

    dealer = request.dealer
    today = timezone.localdate()

    # -------------------------------------------------
    # Today
    # -------------------------------------------------

    today_data = today_figures(dealer, today)

    # -------------------------------------------------
    # Sales overview: week / month / fiscal year
    # -------------------------------------------------

    choice = request.GET.get('range', 'week')
    if choice not in ('week', 'month', 'year'):
        choice = 'week'

    fy, _, _ = report_period(request)

    range_label, start, end, monthly = range_bounds(choice, today, fy)

    series = sales_series(dealer, start, end, monthly=monthly)

    range_totals = {
        key: sum((row[key] for row in series), Decimal('0'))
        for key in ('counter', 'vehicle', 'dues', 'sales', 'total')
    }

    # -------------------------------------------------
    # Position today
    # -------------------------------------------------

    stocks = dealer_stock_rows(dealer)

    customers = list(DealerCustomer.objects.filter(dealer=dealer, is_active=True))
    last_balance = {}
    for row in (
        DealerCustomerLedger.objects
        .filter(customer__dealer=dealer)
        .order_by('customer_id', 'id')
        .values('customer_id', 'balance')
    ):
        last_balance[row['customer_id']] = row['balance']
    for c in customers:
        c.balance = last_balance.get(c.pk, c.opening_balance or Decimal('0'))

    top_due_customers = sorted(
        (c for c in customers if c.balance > 0),
        key=lambda c: c.balance, reverse=True,
    )[:5]

    context = {
        'dealer': dealer,
        'today': today,
        't': today_data,

        'range': choice,
        'range_label': range_label,
        'range_start': start,
        'range_end': end,
        'monthly': monthly,
        'series': series,
        'range_totals': range_totals,

        'customers_owe': customer_receivables([dealer.pk])[dealer.pk],
        'owe_company': dealer_ledger_service.dealer_balance(dealer),
        'stock_value': sum((s.value for s in stocks), Decimal('0')),
        'stock_products': len([s for s in stocks if s.quantity > 0]),
        'pending_dispatches': Dispatch.objects.filter(dealer=dealer, status='PENDING').count(),
        'open_vehicle_dispatches': VehicleDispatch.objects.filter(dealer=dealer, status='OPEN').count(),

        'recent_sales': (
            DealerSale.objects.filter(dealer=dealer)
            .select_related('customer')
            .order_by('-sale_date', '-id')[:6]
        ),
        'low_stock': [s for s in stocks if s.quantity <= 10][:6],
        'top_due_customers': top_due_customers,
    }

    return render(request, 'dashboard/dealer/dashboard.html', context)


@company_required()
def staff_dashboard(request):

    permissions = ModulePermission.objects.filter(
        user=request.user,
        can_view=True
    )

    context = {
        'permissions': permissions,
        'total_products': Product.objects.count(),
        'total_sales': Sale.objects.count(),
    }

    return render(
        request,
        'dashboard/staff/dashboard.html',
        context
    )

@dealer_required
def dealer_staff_dashboard(request):
    """Landing page for dealer staff. Staff allowed to see reports get
    the full dealer dashboard; others get shortcuts to their work."""

    if request.dealer_access.can('REPORT'):
        return redirect('dealer_dashboard')

    return render(
        request,
        'dashboard/dealer_staff/dashboard.html',
        {'dealer': request.dealer}
    )


@super_admin_required
def super_dealer_dashboard(request, pk):
    """Everything about one dealer for the company admin. For every page
    of the dealer's portal use 'Open dealer portal' (read-only)."""

    from django.db.models import Count

    from dealer_portal.models import DealerCustomerLedger
    from dealers.models import DealerPayment, DealerStaff
    from inventory.models import Dispatch

    dealer = get_object_or_404(Dealer, pk=pk)

    fy, date_from, date_to = report_period(request)

    figures = dealer_metrics([dealer], date_from, date_to)[dealer.pk]

    stocks = dealer_stock_rows(dealer)

    opening, ledger_rows, ledger_totals = dealer_ledger_service.dealer_ledger(
        dealer, date_from, date_to
    )

    company_dispatches = (
        Dispatch.objects
        .filter(dealer=dealer, dispatch_date__range=(date_from, date_to))
        .order_by('-dispatch_date', '-id')[:10]
    )

    vehicle_dispatches = (
        VehicleDispatch.objects
        .filter(dealer=dealer, dispatch_date__range=(date_from, date_to))
        .select_related('vehicle')
        .annotate(trip_count=Count('trips', distinct=True))
        .order_by('-dispatch_date', '-id')[:10]
    )

    for vd in vehicle_dispatches:
        vd.sales_total = (
            VehicleDispatchSale.objects.filter(dispatch=vd)
            .aggregate(t=Sum('amount'))['t'] or Decimal('0')
        )

    recent_sales = (
        DealerSale.objects
        .filter(dealer=dealer, sale_date__range=(date_from, date_to))
        .select_related('customer')
        .order_by('-sale_date', '-id')[:10]
    )

    # Customers: what each owes the dealer (latest ledger balance).
    customers = list(
        DealerCustomer.objects.filter(dealer=dealer).order_by('name')
    )
    last_balance = {}
    for row in (
        DealerCustomerLedger.objects
        .filter(customer__dealer=dealer)
        .order_by('customer_id', 'id')
        .values('customer_id', 'balance')
    ):
        last_balance[row['customer_id']] = row['balance']
    for c in customers:
        c.balance = last_balance.get(c.pk, c.opening_balance or Decimal('0'))
    top_due = sorted(
        (c for c in customers if c.balance > 0),
        key=lambda c: c.balance, reverse=True,
    )[:10]

    pending_payments = DealerPayment.objects.filter(dealer=dealer, status='PENDING')

    staff = DealerStaff.objects.filter(dealer=dealer).select_related('user')

    profile = DealerProfile.objects.filter(dealer=dealer).select_related('admin_user').first()

    return render(request, 'dashboard/super_admin/dealer_dashboard.html', {
        'dealer': dealer,
        'profile': profile,
        'f': figures,
        'stocks': stocks,
        'opening': opening,
        'ledgers': list(reversed(ledger_rows)),
        'ledger_totals': ledger_totals,
        'company_dispatches': company_dispatches,
        'vehicle_dispatches': vehicle_dispatches,
        'recent_sales': recent_sales,
        'top_due': top_due,
        'customer_count': len(customers),
        'vehicle_count': DealerVehicle.objects.filter(dealer=dealer).count(),
        'pending_payments': pending_payments,
        'staff': staff,
        'period': (date_from, date_to),
    })


@require_POST
@super_admin_required
def super_dealer_open_portal(request, pk):
    """Open this dealer's portal for the company admin, read-only."""

    from accounts.utils import VIEW_DEALER_SESSION_KEY

    dealer = get_object_or_404(Dealer, pk=pk)

    request.session[VIEW_DEALER_SESSION_KEY] = dealer.pk

    return redirect('dealer_dashboard')


@require_POST
@super_admin_required
def super_dealer_exit_portal(request):

    from accounts.utils import VIEW_DEALER_SESSION_KEY

    dealer_id = request.session.pop(VIEW_DEALER_SESSION_KEY, None)

    if dealer_id and Dealer.objects.filter(pk=dealer_id).exists():
        return redirect('super_dealer_dashboard', dealer_id)

    return redirect('super_dashboard')


@super_admin_required
def super_dealer_statement(request, pk):

    dealer = get_object_or_404(
        Dealer,
        pk=pk
    )

    if request.method == "POST":

        from_date = request.POST.get("from_date")
        to_date = request.POST.get("to_date")

        return redirect(
            f"/dashboard/super/dealer/{dealer.id}/statement/report/?from_date={from_date}&to_date={to_date}"
        )

    return render(
        request,
        "dashboard/super_admin/dealer_statement_form.html",
        {
            "dealer": dealer
        }
    )


@super_admin_required
def super_dealer_statement_report(request, pk):

    dealer = get_object_or_404(
        Dealer,
        pk=pk
    )

    from_date = request.GET.get("from_date")
    to_date = request.GET.get("to_date")

    if not from_date or not to_date:
        return redirect("super_dealer_statement", dealer.pk)

    try:
        date_from = date.fromisoformat(from_date)
        date_to = date.fromisoformat(to_date)
    except ValueError:
        return redirect("super_dealer_statement", dealer.pk)

    if date_from > date_to:
        date_from, date_to = date_to, date_from

    opening_balance, statement, totals = dealer_ledger_service.dealer_ledger(
        dealer, date_from, date_to
    )

    running_balance = totals["closing"]
    total_debit = totals["debit"]
    total_credit = totals["credit"]

    return render(

        request,

        "dashboard/super_admin/dealer_statement.html",

        {

            "dealer": dealer,

            "statement": statement,

            "opening_balance": opening_balance,

            "closing_balance": running_balance,

            "total_debit": total_debit,

            "total_credit": total_credit,

            "from_date": from_date,

            "to_date": to_date,

        }

    )