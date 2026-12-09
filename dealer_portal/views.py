from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from accounts.decorators import dealer_required
from accounts.utils import notify_company
from dealers import ledger as dealer_ledger_service
from dealers.forms import DealerPortalPaymentForm
from dealers.models import DealerPayment, DealerProfile
from fiscal.services import report_period
from expenses.models import DealerExpense, TripExpense
from inventory.models import DealerStock, Dispatch, Product
from inventory.stock import InsufficientStock, change_dealer_stock
from inventory.dispatch_receipt import parse_receipt, record_receipt

from .forms import (
    DealerCustomerForm,
    DealerSponsorForm,
    DealerVehicleForm,
)
from .models import (
    DealerCustomer,
    DealerCustomerLedger,
    DealerCustomerPayment,
    DealerSale,
    DealerSaleItem,
    DealerSalesReturn,
    DealerSalesReturnItem,
    DealerSponsor,
    DealerVehicle,
    VehicleDispatch,
    VehicleDispatchSale,
    VehicleTrip,
    VehicleTripItem,
)
from .utils import add_customer_ledger, record_trip_customer_ledger
from .daily_report import (
    build_daily_report,
    is_last_open_dispatch_closed,
    send_daily_report,
)
from panchamul.atomic import RollbackAndRender, atomic_view


@dealer_required('REPORT', 'can_view')
def dealer_home(request):

    profile = request.dealer_profile

    dealer = profile.dealer

    today = timezone.localdate()

    # -----------------------------
    # Today's Sales
    # -----------------------------
    today_sales = (
        DealerSale.objects.filter(
            dealer=dealer,
            sale_date=today
        ).aggregate(
            total=Sum('total_amount')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Monthly Sales
    # -----------------------------
    month_sales = (
        DealerSale.objects.filter(
            dealer=dealer,
            sale_date__year=today.year,
            sale_date__month=today.month
        ).aggregate(
            total=Sum('total_amount')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Payments
    # -----------------------------
    total_payments = (
        DealerCustomerPayment.objects.filter(
            dealer=dealer
        ).aggregate(
            total=Sum('amount')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Outstanding
    # -----------------------------
    current_balance = (
        DealerSale.objects.filter(
            dealer=dealer
        ).aggregate(
            total=Sum('due_amount')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Returns
    # -----------------------------
    total_returns = (
        DealerSalesReturn.objects.filter(
            dealer=dealer
        ).aggregate(
            total=Sum('total_return_amount')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Products
    # -----------------------------
    total_products = DealerStock.objects.filter(
        dealer=dealer
    ).count()

    # -----------------------------
    # Stock Quantity
    # -----------------------------
    total_stock_qty = (
        DealerStock.objects.filter(
            dealer=dealer
        ).aggregate(
            total=Sum('quantity')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Vehicles
    # -----------------------------
    total_vehicles = DealerVehicle.objects.filter(
        dealer=dealer
    ).count()

    # -----------------------------
    # Open Dispatches
    # -----------------------------
    open_dispatches = VehicleDispatch.objects.filter(
        dealer=dealer,
        status='OPEN'
    ).count()

    # -----------------------------
    # Sponsor Qty
    # -----------------------------
    sponsor_qty = (
        DealerSponsor.objects.filter(
            dealer=dealer
        ).aggregate(
            total=Sum('quantity')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Breakage Qty
    # -----------------------------
    breakage_qty = (
        VehicleTripItem.objects.filter(
            trip__dispatch__dealer=dealer
        ).aggregate(
            total=Sum('breakage_qty')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Leakage Qty
    # -----------------------------
    leakage_qty = (
        VehicleTripItem.objects.filter(
            trip__dispatch__dealer=dealer
        ).aggregate(
            total=Sum('leakage_qty')
        )['total'] or Decimal('0')
    )

    # -----------------------------
    # Recent Sales
    # -----------------------------
    recent_sales = DealerSale.objects.filter(
        dealer=dealer
    ).select_related(
        'customer'
    ).order_by(
        '-id'
    )[:10]

    # -----------------------------
    # Low Stock
    # -----------------------------
    low_stock = DealerStock.objects.filter(
        dealer=dealer,
        quantity__lte=10
    ).select_related(
        'product'
    )

    # -----------------------------
    # Top Outstanding Customers
    # -----------------------------
    top_due_customers = (
        DealerCustomer.objects.filter(
            dealer=dealer
        )
        .annotate(
            total_due=Sum('sales__due_amount')
        )
        .order_by('-total_due')[:5]
    )

    return render(
        request,
        'dashboard/dealer/dashboard.html',
        {
            'dealer': dealer,

            'today_sales': today_sales,
            'month_sales': month_sales,

            'current_balance': current_balance,
            'total_payments': total_payments,
            'total_returns': total_returns,

            'total_products': total_products,
            'total_stock_qty': total_stock_qty,

            'total_vehicles': total_vehicles,
            'open_dispatches': open_dispatches,

            'sponsor_qty': sponsor_qty,
            'breakage_qty': breakage_qty,
            'leakage_qty': leakage_qty,

            'recent_sales': recent_sales,
            'low_stock': low_stock,
            'top_due_customers': top_due_customers,
        }
    )


@dealer_required('STOCK', 'can_view')
def dealer_stock_list(request):

    try:
        profile = request.dealer_profile

        dealer = profile.dealer

    except DealerProfile.DoesNotExist:
        return redirect('login')

    stocks = DealerStock.objects.filter(
        dealer=dealer
    ).select_related(
        'product'
    ).order_by(
        'product__name'
    )

    return render(
        request,
        'dealer_portal/dealer_stock_list.html',
        {
            'stocks': stocks
        }
    )


@dealer_required('CUSTOMER', 'can_view')
def dealer_customer_list(request):

    try:
        profile = request.dealer_profile
        dealer = profile.dealer

    except DealerProfile.DoesNotExist:
        return redirect('login')

    customers = (
        DealerCustomer.objects
        .filter(dealer=dealer)
        .order_by('-id')
    )

    # ==========================================
    # SEARCH
    # ==========================================

    search = request.GET.get('search', '').strip()

    if search:
        customers = customers.filter(
            Q(name__icontains=search) |
            Q(phone__icontains=search) |
            Q(email__icontains=search)
        )

    # ==========================================
    # PAGINATION
    # ==========================================

    paginator = Paginator(customers, 15)

    page_number = request.GET.get('page')

    customers = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/customer_list.html',
        {
            'customers': customers,
            'paginator': paginator,
            'search': search,
        }
    )


@dealer_required('CUSTOMER', 'can_add')
def dealer_customer_create(request):

    try:
        profile = request.dealer_profile
        dealer = profile.dealer

    except DealerProfile.DoesNotExist:
        return redirect('login')

    form = DealerCustomerForm(
        request.POST or None
    )

    if form.is_valid():

        customer = form.save(commit=False)
        customer.dealer = dealer
        customer.save()

        return redirect('dealer_customer_list')

    return render(
        request,
        'dealer_portal/customer_create.html',
        {
            'form': form
        }
    )


@dealer_required('CUSTOMER', 'can_edit')
def dealer_customer_edit(request, pk):

    customer = get_object_or_404(
        DealerCustomer,
        pk=pk,
        dealer=request.dealer
    )

    form = DealerCustomerForm(
        request.POST or None,
        instance=customer
    )

    if request.method == 'POST' and form.is_valid():

        form.save()

        messages.success(request, f'Customer {customer.name} saved.')

        return redirect('dealer_customer_list')

    return render(
        request,
        'dealer_portal/customer_create.html',
        {
            'form': form,
            'title': 'Edit Customer',
            'customer': customer,
        }
    )


@require_POST
@dealer_required('CUSTOMER', 'can_delete')
def dealer_customer_delete(request, pk):

    from panchamul.records import delete_or_deactivate

    customer = get_object_or_404(
        DealerCustomer,
        pk=pk,
        dealer=request.dealer
    )

    delete_or_deactivate(request, customer, f'Customer {customer.name}')

    return redirect('dealer_customer_list')


@dealer_required('VEHICLE', 'can_edit')
def vehicle_edit(request, pk):

    vehicle = get_object_or_404(
        DealerVehicle,
        pk=pk,
        dealer=request.dealer
    )

    form = DealerVehicleForm(
        request.POST or None,
        instance=vehicle
    )

    if request.method == 'POST' and form.is_valid():

        form.save()

        messages.success(request, f'Vehicle {vehicle.vehicle_no} saved.')

        return redirect('vehicle_list')

    return render(
        request,
        'dealer_portal/vehicle_create.html',
        {
            'form': form,
            'title': 'Edit Vehicle',
            'vehicle': vehicle,
        }
    )


@require_POST
@dealer_required('VEHICLE', 'can_delete')
def vehicle_delete(request, pk):

    from panchamul.records import delete_or_deactivate

    vehicle = get_object_or_404(
        DealerVehicle,
        pk=pk,
        dealer=request.dealer
    )

    delete_or_deactivate(request, vehicle, f'Vehicle {vehicle.vehicle_no}')

    return redirect('vehicle_list')


def _dispatch_receipt_view(request, pk, is_edit):
    """Approve (is_edit=False) or correct (is_edit=True) a company
    dispatch. The rules are in inventory/dispatch_receipt.py."""

    dealer = request.dealer

    dispatch = get_object_or_404(
        Dispatch,
        pk=pk,
        dealer=dealer
    )

    if is_edit and dispatch.status == 'PENDING':
        return redirect('dealer_dispatch_approval', dispatch.id)

    if not is_edit and dispatch.status != 'PENDING':
        return redirect('dealer_dispatch_edit', dispatch.id)

    items = list(dispatch.items.select_related('product'))

    def page(errors=None):
        return render(
            request,
            'dealer_portal/dispatch_approval.html',
            {
                'dispatch': dispatch,
                'items': items,
                'errors': errors,
                'edit_mode': is_edit,
                'remarks': request.POST.get('receipt_remarks', dispatch.receipt_remarks),
            }
        )

    if request.method != 'POST':
        return page()

    receipts, errors = parse_receipt(items, request.POST)

    if not errors and not receipts:
        errors = ['Dispatch has no items.']

    if errors:
        return page(errors)

    try:

        with transaction.atomic():

            if not is_edit:
                # Claim the dispatch so a double submit can't add the
                # received stock twice.
                claimed = Dispatch.objects.filter(
                    pk=dispatch.pk,
                    status='PENDING'
                ).update(status='APPROVED')

                if not claimed:
                    return redirect('dealer_dispatch_edit', dispatch.id)

            # Lock the items and re-read what was recorded before, so two
            # edits at once can't both apply the same difference.
            locked = {
                i.pk: i for i in
                dispatch.items.select_for_update().select_related('product')
            }

            for r in receipts:
                r.item = locked[r.item.pk]

            record_receipt(
                dispatch,
                receipts,
                request.user,
                remarks=request.POST.get('receipt_remarks', ''),
                is_edit=is_edit,
            )

    except InsufficientStock as e:
        return page([str(e)])

    messages.success(
        request,
        f'Dispatch {dispatch.dispatch_no} '
        + ('updated' if is_edit else 'approved')
        + f'. You are charged Rs. {dispatch.charged_amount:.2f} for the '
        'goods you received. The company has been notified.'
    )

    return redirect('dealer_dispatch_list')


@dealer_required('DISPATCH', 'can_add')
def dealer_dispatch_approve(request, pk):
    return _dispatch_receipt_view(request, pk, is_edit=False)


@dealer_required('DISPATCH', 'can_edit')
def dealer_dispatch_edit(request, pk):
    return _dispatch_receipt_view(request, pk, is_edit=True)


@dealer_required('DISPATCH', 'can_view')
def dealer_dispatch_list(request):

    profile = request.dealer_profile

    dispatches = (
        Dispatch.objects
        .filter(dealer=profile.dealer)
        .order_by('-id')
    )

    # ==========================================
    # SEARCH BY DISPATCH NUMBER
    # ==========================================

    search = request.GET.get('search', '').strip()

    if search:
        dispatches = dispatches.filter(
            Q(dispatch_no__icontains=search)
        )

    # ==========================================
    # PAGINATION
    # ==========================================

    paginator = Paginator(dispatches, 15)

    page_number = request.GET.get('page')

    dispatches = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/dispatch_list.html',
        {
            'dispatches': dispatches,
            'paginator': paginator,
            'search': search,
        }
    )

@dealer_required('DISPATCH', 'can_view')
def dealer_dispatch_detail(request, dispatch_id):

    profile = request.dealer_profile

    dealer = profile.dealer

    dispatch = get_object_or_404(
        Dispatch,
        id=dispatch_id,
        dealer=dealer
    )

    items = list(
        dispatch.items.select_related(
            'product'
        ).all()
    )

    # Per-product charge and the totals for the dispatch report.
    # The dealer is charged received qty x rate (see
    # inventory/dispatch_receipt.py); wasted, leakage and returns are not.
    is_pending = dispatch.status == 'PENDING'

    zero = Decimal('0')
    totals = {
        key: zero
        for key in (
            'dispatched_qty', 'received_qty', 'wasted_qty',
            'leakage_qty', 'returned_qty', 'dispatched_amount',
            'charged_amount', 'wasted_amount', 'leakage_amount',
            'returned_amount',
        )
    }

    for item in items:
        rate = item.rate or zero

        item.charged = (item.received_qty or zero) * rate
        item.wasted_amount = (item.damaged_qty or zero) * rate
        item.leakage_amount = (item.leakage_qty or zero) * rate
        item.returned_amount = (item.returned_qty or zero) * rate

        totals['dispatched_qty'] += item.dispatched_qty or zero
        totals['received_qty'] += item.received_qty or zero
        totals['wasted_qty'] += item.damaged_qty or zero
        totals['leakage_qty'] += item.leakage_qty or zero
        totals['returned_qty'] += item.returned_qty or zero
        totals['dispatched_amount'] += item.amount or zero
        totals['charged_amount'] += item.charged
        totals['wasted_amount'] += item.wasted_amount
        totals['leakage_amount'] += item.leakage_amount
        totals['returned_amount'] += item.returned_amount

    totals['not_received_qty'] = (
        totals['wasted_qty']
        + totals['leakage_qty']
        + totals['returned_qty']
    )

    totals['not_charged_amount'] = (
        totals['wasted_amount']
        + totals['leakage_amount']
        + totals['returned_amount']
    )

    return render(
        request,
        'dealer_portal/dispatch_detail.html',
        {
            'dispatch': dispatch,
            'items': items,
            'is_pending': is_pending,
            'totals': totals,
        }
    )


@dealer_required('SALES', 'can_add')
@atomic_view
def dealer_sale_create(request):

    profile = request.dealer_profile

    dealer = profile.dealer

    products = Product.objects.filter(
        is_active=True
    ).order_by("name")

    customers = DealerCustomer.objects.filter(
        dealer=dealer
    ).order_by("name")

    stocks = (
        DealerStock.objects
        .filter(
            dealer=dealer
        )
        .select_related("product")
    )

    if request.method == "POST":

        customer_id = request.POST.get(
            "customer"
        )

        invoice_no = request.POST.get(
            "invoice_no"
        )

        sale_date = request.POST.get(
            "sale_date"
        )

        paid_amount = Decimal(
            request.POST.get(
                "paid_amount",
                "0"
            ) or "0"
        )

        # -----------------------------------------
        # CUSTOMER
        # -----------------------------------------

        customer = get_object_or_404(
            DealerCustomer,
            id=customer_id,
            dealer=dealer
        )

        # -----------------------------------------
        # BASIC PAYMENT VALIDATION
        # -----------------------------------------

        if paid_amount < 0:

            raise RollbackAndRender(
                "dealer_portal/sale_create.html",
                {
                    "products": products,
                    "customers": customers,
                    "stocks": stocks,
                    "error":
                        "Paid amount cannot be negative."
                }
            )

        # -----------------------------------------
        # CREATE SALE
        # -----------------------------------------

        sale = DealerSale.objects.create(
            dealer=dealer,
            customer=customer,
            invoice_no=invoice_no,
            sale_date=sale_date,
            paid_amount=paid_amount
        )

        total_amount = Decimal("0")

        total_bonus_quantity = Decimal("0")

        product_ids = request.POST.getlist(
            "product[]"
        )

        # -----------------------------------------
        # PRODUCTS
        # -----------------------------------------

        for product_id in product_ids:

            qty = Decimal(
                request.POST.get(
                    f"qty_{product_id}",
                    "0"
                ) or "0"
            )

            bonus_qty = Decimal(
                request.POST.get(
                    f"bonus_{product_id}",
                    "0"
                ) or "0"
            )

            rate = Decimal(
                request.POST.get(
                    f"rate_{product_id}",
                    "0"
                ) or "0"
            )

            # Nothing entered
            if qty <= 0 and bonus_qty <= 0:
                continue

            # -------------------------------------
            # VALIDATION
            # -------------------------------------

            if qty < 0:

                raise RollbackAndRender(
                    "dealer_portal/sale_create.html",
                    {
                        "products": products,
                        "customers": customers,
                        "stocks": stocks,
                        "error":
                            "Sale quantity cannot be negative."
                    }
                )

            if bonus_qty < 0:

                raise RollbackAndRender(
                    "dealer_portal/sale_create.html",
                    {
                        "products": products,
                        "customers": customers,
                        "stocks": stocks,
                        "error":
                            "Bonus quantity cannot be negative."
                    }
                )

            if rate < 0:

                raise RollbackAndRender(
                    "dealer_portal/sale_create.html",
                    {
                        "products": products,
                        "customers": customers,
                        "stocks": stocks,
                        "error":
                            "Rate cannot be negative."
                    }
                )

            # -------------------------------------
            # PRODUCT
            # -------------------------------------

            product = get_object_or_404(
                Product,
                id=product_id,
                is_active=True
            )

            # -------------------------------------
            # DEALER STOCK
            # -------------------------------------

            stock = (
                DealerStock.objects
                .filter(
                    dealer=dealer,
                    product=product
                )
                .first()
            )

            if not stock:

                raise RollbackAndRender(
                    "dealer_portal/sale_create.html",
                    {
                        "products": products,
                        "customers": customers,
                        "stocks": stocks,
                        "error":
                            f"No stock found for "
                            f"{product.name}"
                    }
                )

            # -------------------------------------
            # PHYSICAL STOCK
            # -------------------------------------
            #
            # Sale + Bonus both consume physical stock.
            #

            total_stock_required = (
                qty +
                bonus_qty
            )

            if stock.quantity < total_stock_required:

                raise RollbackAndRender(
                    "dealer_portal/sale_create.html",
                    {
                        "products": products,
                        "customers": customers,
                        "stocks": stocks,
                        "error":
                            f"Insufficient stock for "
                            f"{product.name}. "
                            f"Available: {stock.quantity}, "
                            f"Required: "
                            f"{total_stock_required}"
                    }
                )

            # -------------------------------------
            # AMOUNT
            # -------------------------------------
            #
            # IMPORTANT:
            # Bonus is FREE.
            # Only normal sale quantity is charged.
            #

            amount = qty * rate

            # -------------------------------------
            # CREATE SALE ITEM
            # -------------------------------------

            DealerSaleItem.objects.create(
                sale=sale,
                product=product,
                quantity=qty,
                bonus_quantity=bonus_qty,
                rate=rate,
                amount=amount
            )

            # -------------------------------------
            # DEDUCT PHYSICAL STOCK
            # -------------------------------------

            try:

                change_dealer_stock(
                    dealer,
                    product,
                    -total_stock_required
                )

            except InsufficientStock as e:

                raise RollbackAndRender(
                    "dealer_portal/sale_create.html",
                    {
                        "products": products,
                        "customers": customers,
                        "stocks": stocks,
                        "error": str(e)
                    }
                )

            # -------------------------------------
            # TOTALS
            # -------------------------------------

            total_amount += amount

            total_bonus_quantity += bonus_qty

        # -----------------------------------------
        # SALE TOTALS
        # -----------------------------------------

        sale.total_amount = total_amount

        sale.due_amount = (
            total_amount -
            paid_amount
        )

        sale.save()

        # -----------------------------------------
        # CUSTOMER LEDGER - DEALER SALE
        # -----------------------------------------
        #
        # IMPORTANT:
        # We now send total_bonus_quantity here.
        #

        balance = add_customer_ledger(
            customer=customer,
            entry_type="DEALER_SALE",
            debit=total_amount,
            bonus_quantity=total_bonus_quantity
        )

        # -----------------------------------------
        # CUSTOMER LEDGER - PAYMENT
        # -----------------------------------------

        if paid_amount > 0:

            balance = add_customer_ledger(
                customer=customer,
                entry_type="PAYMENT",
                credit=paid_amount
            )

        # -----------------------------------------
        # FINAL DUE AMOUNT
        # -----------------------------------------

        sale.due_amount = balance

        sale.save()

        return redirect(
            "dealer_sale_list"
        )

    # ---------------------------------------------
    # GET
    # ---------------------------------------------

    return render(
        request,
        "dealer_portal/sale_create.html",
        {
            "products": products,
            "customers": customers,
            "stocks": stocks
        }
    )


@dealer_required('SALES', 'can_view')
def dealer_sale_list(request):

    profile = request.dealer_profile

    sales = (
        DealerSale.objects
        .filter(dealer=profile.dealer)
        .select_related('customer')
        .order_by('-id')
    )

    # =====================================================
    # SEARCH
    # =====================================================

    search = request.GET.get('search', '').strip()

    if search:
        sales = sales.filter(
            Q(invoice_no__icontains=search) |
            Q(customer__name__icontains=search) |
            Q(customer__phone__icontains=search)
        )

    # =====================================================
    # PAGINATION
    # =====================================================

    paginator = Paginator(sales, 15)

    page_number = request.GET.get('page')

    sales = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/sale_list.html',
        {
            'sales': sales,
            'paginator': paginator,
            'search': search,
        }
    )


@dealer_required('SALES', 'can_view')
def dealer_sales_return_list(request):

    profile = request.dealer_profile

    returns = (
        DealerSalesReturn.objects
        .filter(dealer=profile.dealer)
        .select_related(
            'sale',
            'sale__customer'
        )
        .order_by('-id')
    )

    # =====================================================
    # SEARCH
    # =====================================================

    search = request.GET.get('search', '').strip()

    if search:
        returns = returns.filter(
            Q(return_no__icontains=search) |
            Q(sale__invoice_no__icontains=search) |
            Q(sale__customer__name__icontains=search) |
            Q(sale__customer__phone__icontains=search)
        )

    # =====================================================
    # PAGINATION
    # =====================================================

    paginator = Paginator(returns, 15)

    page_number = request.GET.get('page')

    returns = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/sales_return_list.html',
        {
            'returns': returns,
            'paginator': paginator,
            'search': search,
        }
    )

@dealer_required('SALES', 'can_add')
def dealer_sales_return_create(request):

    profile = request.dealer_profile

    dealer = profile.dealer

    sales = DealerSale.objects.filter(
        dealer=dealer
    )

    if request.method == "POST":

        sale_id = request.POST.get(
            "sale"
        )

        return_no = request.POST.get(
            "return_no"
        )

        return_date = request.POST.get(
            "return_date"
        )

        sale = get_object_or_404(
            DealerSale,
            id=sale_id,
            dealer=dealer
        )

        return _create_dealer_sales_return(
            request, dealer, sale, sales, return_no, return_date
        )

    return render(
        request,
        "dealer_portal/sales_return_create.html",
        {
            "sales": sales
        }
    )


@atomic_view
def _create_dealer_sales_return(
    request, dealer, sale, sales, return_no, return_date
):
    """Body of dealer_sales_return_create; runs inside one transaction."""

    sales_return = DealerSalesReturn.objects.create(
        dealer=dealer,
        sale=sale,
        return_no=return_no,
        return_date=return_date
    )

    total_return = Decimal("0")

    for item in sale.items.all():

        qty = Decimal(
            request.POST.get(
                f"return_qty_{item.id}",
                0
            ) or 0
        )

        if qty <= 0:
            continue

        # -----------------------------
        # Prevent over return
        # -----------------------------
        already_returned = (
            DealerSalesReturnItem.objects.filter(
                sale_item=item
            ).aggregate(
                total=Sum("return_qty")
            )["total"] or Decimal("0")
        )

        available_qty = (
            item.quantity -
            already_returned
        )

        if qty > available_qty:

            raise RollbackAndRender(
                "dealer_portal/sales_return_create.html",
                {
                    "sales": sales,
                    "error":
                    f"You can return only {available_qty} of {item.product.name}."
                }
            )

        amount = qty * item.rate

        DealerSalesReturnItem.objects.create(
            sales_return=sales_return,
            sale_item=item,
            product=item.product,
            return_qty=qty,
            rate=item.rate,
            amount=amount
        )

        change_dealer_stock(
            dealer,
            item.product,
            qty
        )

        total_return += amount

    # -----------------------------
    # Save Return
    # -----------------------------
    sales_return.total_return_amount = total_return
    sales_return.refund_amount = max(total_return - sale.due_amount, Decimal("0"))
    sales_return.save()

    # -----------------------------
    # Update Sale Due
    # -----------------------------
    if total_return >= sale.due_amount:

        sale.due_amount = Decimal("0")

    else:

        sale.due_amount -= total_return

    sale.save()

    # -----------------------------
    # Update Customer Ledger
    # -----------------------------
    add_customer_ledger(
        customer=sale.customer,
        entry_type="SALES_RETURN",
        credit=total_return
    )

    return redirect(
        "dealer_sales_return_list"
    )


@dealer_required('CUSTOMER', 'can_view')
def dealer_customer_payment_list(request):

    profile = request.dealer_profile

    payments = (
        DealerCustomerPayment.objects
        .filter(dealer=profile.dealer)
        .select_related('customer')
        .order_by('-id')
    )

    # ==========================================
    # SEARCH
    # ==========================================

    search = request.GET.get('search', '').strip()

    if search:
        payments = payments.filter(
            Q(customer__name__icontains=search) |
            Q(customer__phone__icontains=search)
        )

    # ==========================================
    # PAGINATION
    # ==========================================

    paginator = Paginator(payments, 15)

    page_number = request.GET.get('page')

    payments = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/customer_payment_list.html',
        {
            'payments': payments,
            'paginator': paginator,
            'search': search,
        }
    )
@dealer_required('CUSTOMER', 'can_add')
def dealer_customer_payment_create(request):

    profile = request.dealer_profile

    dealer = profile.dealer

    customers = DealerCustomer.objects.filter(
        dealer=dealer,
        is_active=True
    )

    if request.method == "POST":

        # Only this dealer's customers can be paid against.
        customer = get_object_or_404(
            DealerCustomer,
            id=request.POST.get("customer") or 0,
            dealer=dealer
        )

        error = None

        try:
            amount = Decimal(request.POST.get("amount") or "0")
        except Exception:
            amount = Decimal("0")

        payment_date = parse_date(request.POST.get("payment_date") or "")

        if amount <= 0:
            error = "Enter an amount more than 0."
        elif payment_date is None:
            error = "Enter the payment date."

        if error:
            messages.error(request, error)
            return render(
                request,
                "dealer_portal/customer_payment_create.html",
                {"customers": customers}
            )

        _record_dealer_customer_payment(dealer, customer, amount, payment_date)

        messages.success(
            request,
            f"Payment of Rs. {amount} from {customer.name} recorded."
        )

        return redirect(
            "dealer_customer_payment_list"
        )

    return render(
        request,
        "dealer_portal/customer_payment_create.html",
        {
            "customers": customers
        }
    )


@transaction.atomic
def _record_dealer_customer_payment(dealer, customer, amount, payment_date):
    """Save the payment, settle the oldest unpaid counter sales first and
    credit the customer ledger, all together."""

    DealerCustomerPayment.objects.create(
        dealer=dealer,
        customer=customer,
        amount=amount,
        payment_date=payment_date
    )

    remaining = amount

    sales = DealerSale.objects.filter(
        dealer=dealer,
        customer=customer,
        due_amount__gt=0
    ).order_by(
        "sale_date",
        "id"
    )

    for sale in sales:

        if remaining <= 0:
            break

        if remaining >= sale.due_amount:

            remaining -= sale.due_amount

            sale.due_amount = Decimal("0")

        else:

            sale.due_amount -= remaining

            remaining = Decimal("0")

        sale.save()

    add_customer_ledger(
        customer=customer,
        entry_type="PAYMENT",
        credit=amount,
        reference=f"Payment received on {payment_date}",
    )


@dealer_required('CUSTOMER', 'can_view')
def dealer_customer_ledger_list(request):

    profile = request.dealer_profile

    # =====================================================
    # CUSTOMERS
    # =====================================================

    customers = DealerCustomer.objects.filter(
        dealer=profile.dealer,
        is_active=True
    ).order_by('name')

    # =====================================================
    # SEARCH BY NAME OR PHONE
    # =====================================================

    search = request.GET.get('search', '').strip()

    if search:
        customers = customers.filter(
            Q(name__icontains=search) |
            Q(phone__icontains=search)
        )

    # =====================================================
    # PAGINATION
    # =====================================================

    paginator = Paginator(customers, 15)

    page_number = request.GET.get('page')

    customers = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/customer_ledger_list.html',
        {
            'customers': customers,
            'paginator': paginator,
            'search': search,
        }
    )


@dealer_required('CUSTOMER', 'can_view')
def dealer_customer_ledger_detail(request, customer_id):

    profile = request.dealer_profile

    try:
        customer = DealerCustomer.objects.get(
            id=customer_id
        )

    except DealerCustomer.DoesNotExist:

        return render(
            request,
            "dealer_portal/customer_ledger_detail.html",
            {
                "customer": None,
                "ledger_entries": [],
                "total_debit": Decimal("0"),
                "total_credit": Decimal("0"),
                "total_bonus": Decimal("0"),
                "balance": Decimal("0"),
                "error": "Customer does not exist."
            }
        )

    if customer.dealer_id != profile.dealer.id:

        return render(
            request,
            "dealer_portal/customer_ledger_detail.html",
            {
                "customer": None,
                "ledger_entries": [],
                "total_debit": Decimal("0"),
                "total_credit": Decimal("0"),
                "total_bonus": Decimal("0"),
                "balance": Decimal("0"),
                "error": "Customer does not exist."
            }
        )

    # =====================================================
    # LEDGER ENTRIES
    # =====================================================

    ledger_queryset = (
        DealerCustomerLedger.objects
        .filter(customer=customer)
        .order_by("id")
    )

    # =====================================================
    # TOTALS
    # Keep existing calculations unchanged
    # =====================================================

    total_debit = sum(
        (entry.debit for entry in ledger_queryset),
        Decimal("0")
    )

    total_credit = sum(
        (entry.credit for entry in ledger_queryset),
        Decimal("0")
    )

    total_bonus = sum(
        (entry.bonus_quantity for entry in ledger_queryset),
        Decimal("0")
    )

    # =====================================================
    # BALANCE
    # =====================================================

    last_entry = ledger_queryset.last()

    balance = (
        last_entry.balance
        if last_entry
        else Decimal("0")
    )

    # =====================================================
    # PAGINATION
    # =====================================================

    paginator = Paginator(ledger_queryset, 15)

    page_number = request.GET.get("page")

    ledger_entries = paginator.get_page(page_number)

    # =====================================================
    # RETURN
    # =====================================================

    return render(
        request,
        "dealer_portal/customer_ledger_detail.html",
        {
            "customer": customer,
            "ledger_entries": ledger_entries,

            "total_debit": total_debit,
            "total_credit": total_credit,
            "total_bonus": total_bonus,
            "balance": balance,

            # Pagination
            "paginator": paginator,
        }
    )


@dealer_required('CUSTOMER', 'can_view')
def dealer_outstanding_report(request):

    profile = request.dealer_profile

    dealer = profile.dealer

    customers = DealerCustomer.objects.filter(
        dealer=dealer,
        is_active=True
    ).order_by('name')

    # =====================================================
    # SEARCH
    # =====================================================

    search = request.GET.get('search', '').strip()

    if search:
        customers = customers.filter(
            Q(name__icontains=search) |
            Q(phone__icontains=search)
        )

    # =====================================================
    # BUILD REPORT
    # =====================================================

    report = []

    for customer in customers:

        sales_total = (
            DealerSale.objects.filter(
                dealer=dealer,
                customer=customer
            ).aggregate(
                total=Sum('total_amount')
            )['total'] or 0
        )

        payments_total = (
            DealerCustomerPayment.objects.filter(
                dealer=dealer,
                customer=customer
            ).aggregate(
                total=Sum('amount')
            )['total'] or 0
        )

        returns_total = (
            DealerSalesReturn.objects.filter(
                dealer=dealer,
                sale__customer=customer
            ).aggregate(
                total=Sum('total_return_amount')
            )['total'] or 0
        )

        outstanding = (
            sales_total
            - payments_total
            - returns_total
        )

        report.append({
            'customer': customer,
            'sales': sales_total,
            'payments': payments_total,
            'returns': returns_total,
            'outstanding': outstanding
        })

    # =====================================================
    # PAGINATION
    # =====================================================

    paginator = Paginator(report, 15)

    page_number = request.GET.get('page')

    report = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/outstanding_report.html',
        {
            'report': report,
            'paginator': paginator,
            'search': search,
        }
    )


@dealer_required('VEHICLE', 'can_view')
def vehicle_list(request):

    profile = request.dealer_profile

    vehicles = DealerVehicle.objects.filter(
        dealer=profile.dealer
    ).order_by(
        'vehicle_no'
    )

    return render(
        request,
        'dealer_portal/vehicle_list.html',
        {
            'vehicles': vehicles
        }
    )


@dealer_required('VEHICLE', 'can_add')
def vehicle_create(request):

    profile = request.dealer_profile

    if request.method == 'POST':

        form = DealerVehicleForm(
            request.POST
        )

        if form.is_valid():

            vehicle = form.save(
                commit=False
            )

            vehicle.dealer = (
                profile.dealer
            )

            vehicle.save()

            return redirect(
                'vehicle_list'
            )

    else:

        form = DealerVehicleForm()

    return render(
        request,
        'dealer_portal/vehicle_create.html',
        {
            'form': form
        }
    )

@dealer_required('VEHICLE', 'can_view')
def vehicle_dispatch_list(request):

    profile = request.dealer_profile

    dispatches = (
        VehicleDispatch.objects
        .filter(
            dealer=profile.dealer
        )
        .select_related(
            'vehicle'
        )
        .order_by(
            '-id'
        )
    )

    # =====================================================
    # SEARCH
    # =====================================================

    search = request.GET.get(
        'search',
        ''
    ).strip()

    if search:
        dispatches = dispatches.filter(
            Q(dispatch_no__icontains=search) |
            Q(vehicle__vehicle_no__icontains=search)
        )

    # =====================================================
    # PAGINATION
    # =====================================================

    paginator = Paginator(
        dispatches,
        15
    )

    page_number = request.GET.get(
        'page'
    )

    dispatches = paginator.get_page(
        page_number
    )

    return render(
        request,
        'dealer_portal/vehicle_dispatch_list.html',
        {
            'dispatches': dispatches,
            'paginator': paginator,
            'search': search,
        }
    )


@dealer_required('VEHICLE', 'can_add')
def vehicle_dispatch_create(request):

    # -----------------------------------
    # Dealer Profile
    # -----------------------------------

    profile = request.dealer_profile

    dealer = profile.dealer

    # -----------------------------------
    # Active Vehicles
    # -----------------------------------

    vehicles = DealerVehicle.objects.filter(
        dealer=dealer,
        is_active=True
    ).order_by("vehicle_no")

    # -----------------------------------
    # POST
    # -----------------------------------

    if request.method == "POST":

        vehicle_id = request.POST.get("vehicle")
        driver_name = request.POST.get("driver_name", "").strip()

        # -------------------------------
        # Validate Vehicle
        # -------------------------------

        if not vehicle_id:
            return render(
                request,
                "dealer_portal/vehicle_dispatch_create.html",
                {
                    "vehicles": vehicles,
                    "error": "Please select a vehicle."
                }
            )

        vehicle = get_object_or_404(
            DealerVehicle,
            id=vehicle_id,
            dealer=dealer,
            is_active=True
        )

        # -------------------------------
        # Driver Name
        # -------------------------------

        if not driver_name:

            # If no driver was manually entered,
            # use the driver's name stored against vehicle.

            driver_name = (
                getattr(vehicle, "driver_name", "")
                or ""
            ).strip()

        # -------------------------------
        # Current Date & Time
        # -------------------------------

        now = timezone.localtime()

        dispatch_date = now.date()
        dispatch_time = now.time()

        # -------------------------------
        # Check Existing Open Dispatch
        # -------------------------------

        dispatch = VehicleDispatch.objects.filter(
            dealer=dealer,
            vehicle=vehicle,
            dispatch_date=dispatch_date,
            status="OPEN"
        ).first()

        if dispatch:

            return redirect(
                "vehicle_dispatch_detail",
                dispatch.id
            )

        # -------------------------------
        # Generate Dispatch Number
        # -------------------------------

        last_dispatch = (
            VehicleDispatch.objects
            .order_by("-id")
            .first()
        )

        if last_dispatch:
            dispatch_number = last_dispatch.id + 1
        else:
            dispatch_number = 1

        dispatch_no = f"VD-{dispatch_number}"

        # -------------------------------
        # Create Dispatch
        # -------------------------------

        dispatch = VehicleDispatch.objects.create(

            dealer=dealer,

            vehicle=vehicle,

            dispatch_no=dispatch_no,

            dispatch_date=dispatch_date,

            dispatch_time=dispatch_time,

            driver_name=driver_name,

            status="OPEN"
        )

        return redirect(
            "vehicle_dispatch_detail",
            dispatch.id
        )

    # -----------------------------------
    # GET
    # -----------------------------------

    return render(
        request,
        "dealer_portal/vehicle_dispatch_create.html",
        {
            "vehicles": vehicles
        }
    )


@dealer_required('VEHICLE', 'can_edit')
def vehicle_dispatch_close(request, pk):

    # ==========================================
    # DEALER PROFILE
    # ==========================================

    profile = request.dealer_profile

    dealer = profile.dealer

    # ==========================================
    # GET DISPATCH
    # ==========================================

    dispatch = get_object_or_404(
        VehicleDispatch,
        pk=pk,
        dealer=dealer
    )

    # ==========================================
    # GET ALL TRIPS
    # ==========================================

    trips = (
        dispatch.trips
        .prefetch_related(
            "items__product"
        )
        .order_by(
            "trip_no"
        )
    )

    # ==========================================
    # IMPORTANT:
    # ALL TRIPS MUST BE CLOSED FIRST
    # ==========================================

    open_trips = trips.filter(
        is_closed=False
    )

    # ==========================================
    # FINANCIAL SUMMARY
    # ==========================================

    cash_sales = Decimal("0")
    fonepay_sales = Decimal("0")
    credit_sales = Decimal("0")

    # ==========================================
    # GET VEHICLE SALES
    # ==========================================
    #
    # VehicleDispatchSale belongs to the dispatch.
    #
    # Therefore all sales belonging to this
    # dispatch are included here.
    #
    # ==========================================

    vehicle_sales = (
        VehicleDispatchSale.objects
        .filter(
            dispatch=dispatch
        )
        .select_related(
            "customer",
            "product"
        )
        .order_by("id")
    )

    for sale in vehicle_sales:

        amount = sale.amount or Decimal("0")

        if sale.payment_mode == "CASH":

            cash_sales += amount

        elif sale.payment_mode == "FONEPAY":

            fonepay_sales += amount

        elif sale.payment_mode == "CREDIT":

            credit_sales += amount

    # ==========================================
    # TOTAL SALES
    # ==========================================

    total_sales = (
        cash_sales
        + fonepay_sales
        + credit_sales
    )

    # ==========================================
    # TRIP EXPENSES
    # ==========================================

    trip_expenses = (
        TripExpense.objects
        .filter(
            trip__dispatch=dispatch
        )
        .select_related(
            "trip"
        )
        .order_by(
            "trip__trip_no",
            "id"
        )
    )

    # ==========================================
    # TOTAL EXPENSE
    # ==========================================

    total_trip_expenses = Decimal("0")

    for expense in trip_expenses:

        total_trip_expenses += (
            expense.amount or Decimal("0")
        )

    # ==========================================
    # NET PHYSICAL CASH
    # ==========================================
    #
    # Expenses are deducted ONLY from CASH.
    #
    # FONEPAY = digital
    # CREDIT  = receivable
    #
    # ==========================================

    net_cash = (
        cash_sales
        - total_trip_expenses
    )

    # ==========================================
    # IF TRIPS ARE STILL OPEN
    # ==========================================

    if open_trips.exists():

        return render(
            request,
            "dealer_portal/vehicle_dispatch_close.html",
            {
                "dispatch": dispatch,
                "trips": trips,
                "open_trips": open_trips,

                # Financial data
                "vehicle_sales": vehicle_sales,

                "cash_sales": cash_sales,
                "fonepay_sales": fonepay_sales,
                "credit_sales": credit_sales,
                "total_sales": total_sales,

                "trip_expenses": trip_expenses,
                "total_trip_expenses": total_trip_expenses,

                "net_cash": net_cash,

                "error":
                    "All vehicle trips must be closed "
                    "before closing this dispatch."
            }
        )

    # ==========================================
    # BUILD DISPATCH SUMMARY
    # ==========================================

    summary = {}

    for trip in trips:

        for item in trip.items.all():

            pid = item.product.id

            if pid not in summary:

                summary[pid] = {

                    "product": item.product,

                    "loaded": Decimal("0"),

                    "sold": Decimal("0"),

                    "bonus": Decimal("0"),

                    "returned": Decimal("0"),

                    "breakage": Decimal("0"),

                    "leakage": Decimal("0"),

                    "sponsor": Decimal("0"),

                    "sales_amount": Decimal("0"),

                    "trip_items": []

                }

            row = summary[pid]

            row["loaded"] += item.dispatch_qty

            row["sold"] += item.sold_qty

            row["bonus"] += item.bonus_qty

            row["returned"] += item.return_qty

            row["breakage"] += item.breakage_qty

            row["leakage"] += item.leakage_qty

            row["sponsor"] += item.sponsor_qty

            row["sales_amount"] += item.sales_amount

            row["trip_items"].append(item)

    # ==========================================
    # FINAL RECONCILIATION
    # ==========================================

    for pid, row in summary.items():

        accounted = (

            row["sold"]
            + row["bonus"]
            + row["returned"]
            + row["breakage"]
            + row["leakage"]
            + row["sponsor"]
        )

        row["accounted"] = accounted

        row["matched"] = (
            accounted == row["loaded"]
        )

    # ==========================================
    # CLOSE DISPATCH
    # ==========================================

    if request.method == "POST":

        # --------------------------------------
        # MAKE SURE EVERYTHING MATCHES
        # --------------------------------------

        for pid, row in summary.items():

            if row["accounted"] != row["loaded"]:

                return render(
                    request,
                    "dealer_portal/vehicle_dispatch_close.html",
                    {
                        "dispatch": dispatch,
                        "trips": trips,

                        "summary": summary.values(),

                        # Financial data
                        "vehicle_sales": vehicle_sales,

                        "cash_sales": cash_sales,
                        "fonepay_sales": fonepay_sales,
                        "credit_sales": credit_sales,
                        "total_sales": total_sales,

                        "trip_expenses": trip_expenses,
                        "total_trip_expenses":
                            total_trip_expenses,

                        "net_cash": net_cash,

                        "error":
                            f"{row['product'].name}: "
                            f"Loaded {row['loaded']} but "
                            f"accounted {row['accounted']}. "
                            f"All quantities must match."
                    }
                )

        # --------------------------------------
        # CLOSE DISPATCH
        # --------------------------------------

        dispatch.status = "CLOSED"
        dispatch.return_date = date.today()
        dispatch.save()

        messages.success(
            request,
            f"Dispatch {dispatch.dispatch_no} closed."
        )

        # The last open vehicle dispatch of the day: email the day's
        # report to the dealer's report emails.
        if is_last_open_dispatch_closed(dispatch):

            log = send_daily_report(
                dealer,
                dispatch.dispatch_date,
                trigger="AUTO",
                user=request.user,
            )

            if log.status == "SENT":
                messages.success(
                    request,
                    f"That was the last vehicle dispatch of "
                    f"{dispatch.dispatch_date:%d %b}. The daily report was "
                    f"emailed to {len(dealer.report_email_list)} address(es)."
                )
            elif log.status == "FAILED":
                messages.warning(
                    request,
                    "The daily report could not be emailed. You can send "
                    "it again from Reports > Daily Report."
                )
            else:
                messages.info(
                    request,
                    "No report emails are set for your dealer, so the daily "
                    "report was not emailed. Ask the company to add them."
                )

        return redirect(
            "vehicle_dispatch_list"
        )

    # ==========================================
    # GET
    # ==========================================

    return render(
        request,
        "dealer_portal/vehicle_dispatch_close.html",
        {
            "dispatch": dispatch,
            "trips": trips,

            "summary": summary.values(),

            # Financial data
            "vehicle_sales": vehicle_sales,

            "cash_sales": cash_sales,
            "fonepay_sales": fonepay_sales,
            "credit_sales": credit_sales,
            "total_sales": total_sales,

            "trip_expenses": trip_expenses,
            "total_trip_expenses":
                total_trip_expenses,

            "net_cash": net_cash,
        }
    )


@dealer_required('VEHICLE', 'can_view')
def vehicle_dispatch_report(request, pk):

    # =========================================================
    # GET DEALER PROFILE
    # =========================================================

    profile = request.dealer_profile

    # =========================================================
    # GET DISPATCH
    # ONLY CURRENT DEALER'S DISPATCH
    # =========================================================

    dispatch = get_object_or_404(
        VehicleDispatch,
        pk=pk,
        dealer=profile.dealer
    )

    # =========================================================
    # GET TRIPS
    # =========================================================

    trips = dispatch.trips.prefetch_related(
        "items__product",
        "expenses"
    )

    # =========================================================
    # GET SALES
    # =========================================================

    sales = dispatch.sales.select_related(
        "product",
        "customer"
    )

    # =========================================================
    # SUMMARY DICTIONARY
    # =========================================================

    summary = {}

    # =========================================================
    # GRAND TOTALS
    # =========================================================

    grand_total = Decimal("0")
    grand_qty = Decimal("0")

    grand_cash = Decimal("0")
    grand_fonepay = Decimal("0")
    grand_credit = Decimal("0")

    grand_bonus = Decimal("0")

    # =========================================================
    # TRIP EXPENSE TOTAL
    # =========================================================

    grand_trip_expenses = Decimal("0")

    # =========================================================
    # TRIP SUMMARY
    # =========================================================

    for trip in trips:

        for item in trip.items.all():

            pid = item.product.id

            if pid not in summary:

                summary[pid] = {

                    "product": item.product,

                    "loaded": Decimal("0"),

                    "sold": Decimal("0"),

                    "returned": Decimal("0"),

                    "breakage": Decimal("0"),

                    "leakage": Decimal("0"),

                    "sponsor": Decimal("0"),

                    "sales_amount": Decimal("0"),

                    "sales_qty": Decimal("0"),

                    "sales_bonus": Decimal("0"),

                    "sales": [],

                }

            row = summary[pid]

            row["loaded"] += item.dispatch_qty

            row["sold"] += item.sold_qty

            row["returned"] += item.return_qty

            row["breakage"] += item.breakage_qty

            row["leakage"] += item.leakage_qty

            row["sponsor"] += item.sponsor_qty

    # =========================================================
    # SALES SUMMARY
    # =========================================================

    for sale in sales:

        pid = sale.product.id

        if pid not in summary:

            summary[pid] = {

                "product": sale.product,

                "loaded": Decimal("0"),

                "sold": Decimal("0"),

                "returned": Decimal("0"),

                "breakage": Decimal("0"),

                "leakage": Decimal("0"),

                "sponsor": Decimal("0"),

                "sales_amount": Decimal("0"),

                "sales_qty": Decimal("0"),

                "sales_bonus": Decimal("0"),

                "sales": [],

            }

        row = summary[pid]

        # Add sale row

        row["sales"].append(sale)

        # Quantity

        row["sales_qty"] += sale.quantity

        # Bonus

        row["sales_bonus"] += sale.bonus_quantity

        # Amount

        row["sales_amount"] += sale.amount

        # Grand totals

        grand_qty += sale.quantity

        grand_bonus += sale.bonus_quantity

        grand_total += sale.amount

        # =====================================================
        # PAYMENT MODE
        # =====================================================

        if sale.payment_mode == "CASH":

            grand_cash += sale.amount

        elif sale.payment_mode == "FONEPAY":

            grand_fonepay += sale.amount

        elif sale.payment_mode == "CREDIT":

            grand_credit += sale.amount

    # =========================================================
    # TRIP EXPENSES
    # =========================================================

    trip_expenses = TripExpense.objects.filter(
        trip__dispatch=dispatch
    ).select_related(
        "trip",
        "created_by"
    ).order_by(
        "trip__trip_no",
        "id"
    )

    # =========================================================
    # TOTAL TRIP EXPENSE
    # =========================================================

    for expense in trip_expenses:

        grand_trip_expenses += expense.amount

    # =========================================================
    # NET CASH
    #
    # ONLY CASH SALES ARE REDUCED BY TRIP EXPENSES
    #
    # FONEPAY IS NOT REDUCED
    # CREDIT IS NOT REDUCED
    # =========================================================

    net_cash = grand_cash - grand_trip_expenses

    # =========================================================
    # GRAND SALES TOTAL
    #
    # CASH + FONEPAY + CREDIT
    # =========================================================

    grand_total = (
        grand_cash
        + grand_fonepay
        + grand_credit
    )

    # =========================================================
    # RENDER
    # =========================================================

    return render(
    request,
    "dealer_portal/vehicle_dispatch_report.html",
    {
        "dispatch": dispatch,
        "trips": trips,
        "summary": summary.values(),
        "grand_total": grand_total,
        "grand_qty": grand_qty,
        "grand_bonus": grand_bonus,
        "grand_cash": grand_cash,
        "grand_fonepay": grand_fonepay,
        "grand_credit": grand_credit,
        "trip_expenses": trip_expenses,
        "grand_trip_expenses": grand_trip_expenses,
        "net_cash": net_cash,
    }
)


@dealer_required('VEHICLE', 'can_view')
def vehicle_trip_detail(request, trip_id):

    # =========================================================
    # DEALER PROFILE
    # =========================================================

    profile = request.dealer_profile

    dealer = profile.dealer

    # =========================================================
    # GET TRIP
    # =========================================================

    trip = get_object_or_404(
        VehicleTrip.objects
        .select_related(
            "dispatch",
            "dispatch__vehicle"
        )
        .prefetch_related(
            "items__product"
        ),
        id=trip_id,
        dispatch__dealer=dealer
    )

    # =========================================================
    # VEHICLE SALES
    # =========================================================
    #
    # VehicleDispatchSale is linked to dispatch,
    # not directly to VehicleTrip.
    #
    # Therefore we filter using:
    # sale.dispatch = trip.dispatch
    #
    # The close-trip logic creates one sale record
    # for each payment split.
    #
    # Example:
    #
    # Customer A - Rs. 5,000 - CASH
    # Customer A - Rs. 2,000 - FONEPAY
    # Customer B - Rs. 3,000 - CREDIT
    #
    # These remain separate records.
    # =========================================================

    vehicle_sales = (
        VehicleDispatchSale.objects
        .filter(
            dispatch=trip.dispatch
        )
        .select_related(
            "customer",
            "product"
        )
        .order_by("id")
    )

    # =========================================================
    # PAYMENT TOTALS
    # =========================================================

    cash_sales = Decimal("0")
    fonepay_sales = Decimal("0")
    credit_sales = Decimal("0")

    for sale in vehicle_sales:

        amount = sale.amount or Decimal("0")

        if sale.payment_mode == "CASH":

            cash_sales += amount

        elif sale.payment_mode == "FONEPAY":

            fonepay_sales += amount

        elif sale.payment_mode == "CREDIT":

            credit_sales += amount

    # =========================================================
    # TOTAL SALES
    # =========================================================

    total_sales = (
        cash_sales
        + fonepay_sales
        + credit_sales
    )

    # =========================================================
    # TRIP EXPENSES
    # =========================================================

    trip_expenses = (
        TripExpense.objects
        .filter(
            trip=trip
        )
        .order_by("id")
    )

    # =========================================================
    # TOTAL TRIP EXPENSE
    # =========================================================

    total_trip_expenses = Decimal("0")

    for expense in trip_expenses:

        total_trip_expenses += (
            expense.amount or Decimal("0")
        )

    # =========================================================
    # NET CASH
    # =========================================================
    #
    # IMPORTANT:
    #
    # Only CASH sales are reduced by trip expenses.
    #
    # FONEPAY is digital.
    # CREDIT is customer receivable.
    #
    # Therefore:
    #
    # Net Cash = Cash Sales - Trip Expenses
    # =========================================================

    net_cash = (
        cash_sales
        - total_trip_expenses
    )

    # =========================================================
    # CONTEXT
    # =========================================================

    context = {
        "trip": trip,

        # Sales records
        "vehicle_sales": vehicle_sales,

        # Payment totals
        "cash_sales": cash_sales,
        "fonepay_sales": fonepay_sales,
        "credit_sales": credit_sales,
        "total_sales": total_sales,

        # Expenses
        "trip_expenses": trip_expenses,
        "total_trip_expenses": total_trip_expenses,

        # Final physical cash
        "net_cash": net_cash,
    }

    return render(
        request,
        "dealer_portal/vehicle_trip_detail.html",
        context
    )


#now its working for vehicle dispatch for dealer for latesst update
@dealer_required('VEHICLE', 'can_view')
def vehicle_dispatch_detail(request, pk):

    profile = request.dealer_profile

    dispatch = get_object_or_404(
        VehicleDispatch,
        id=pk,
        dealer=profile.dealer
    )

    trips = VehicleTrip.objects.filter(
        dispatch=dispatch
    ).order_by("trip_no")

    context = {

        "dispatch": dispatch,

        "trips": trips,

    }

    return render(
        request,
        "dealer_portal/vehicle_dispatch_detail.html",
        context
    )


@dealer_required('VEHICLE', 'can_add')
def vehicle_trip_create(request, dispatch_id):

    profile = request.dealer_profile

    dispatch = get_object_or_404(
        VehicleDispatch,
        id=dispatch_id,
        dealer=profile.dealer,
        status="OPEN"
    )

    stocks = DealerStock.objects.filter(
        dealer=profile.dealer
    ).select_related("product")

    if request.method == "POST":

        return _create_vehicle_trip(request, dispatch, stocks)

    return render(
        request,
        "dealer_portal/vehicle_trip_create.html",
        {
            "dispatch": dispatch,
            "stocks": stocks
        }
    )


@atomic_view
def _create_vehicle_trip(request, dispatch, stocks):
    """Body of vehicle_trip_create; runs inside one transaction."""

    trip = VehicleTrip.objects.create(
        dispatch=dispatch,
        trip_no=dispatch.trips.count() + 1
    )

    for stock in stocks:

        qty = Decimal(
            request.POST.get(
                f"qty_{stock.product.id}",
                0
            ) or 0
        )

        if qty <= 0:
            continue

        if qty > stock.quantity:

            raise RollbackAndRender(
                "dealer_portal/vehicle_trip_create.html",
                {
                    "dispatch": dispatch,
                    "stocks": stocks,
                    "error": f"Not enough stock for {stock.product.name}"
                }
            )

        VehicleTripItem.objects.create(
            trip=trip,
            product=stock.product,
            dispatch_qty=qty
        )

        try:

            change_dealer_stock(
                dispatch.dealer,
                stock.product,
                -qty
            )

        except InsufficientStock as e:

            raise RollbackAndRender(
                "dealer_portal/vehicle_trip_create.html",
                {
                    "dispatch": dispatch,
                    "stocks": stocks,
                    "error": str(e)
                }
            )

    return redirect(
        "vehicle_dispatch_detail",
        dispatch.id
    )


@dealer_required('VEHICLE', 'can_edit')
@atomic_view
def vehicle_trip_close(request, trip_id):

    # =====================================================
    # DEALER PROFILE
    # =====================================================

    profile = request.dealer_profile

    dealer = profile.dealer

    # =====================================================
    # GET TRIP
    # =====================================================

    trip = get_object_or_404(
        VehicleTrip.objects
        .select_related(
            "dispatch",
            "dispatch__vehicle"
        )
        .prefetch_related(
            "items__product"
        ),
        id=trip_id,
        dispatch__dealer=dealer
    )

    # =====================================================
    # CUSTOMERS
    # =====================================================

    customers = (
        DealerCustomer.objects
        .filter(dealer=dealer)
        .order_by("name")
    )

    # =====================================================
    # ALREADY CLOSED
    # =====================================================

    if trip.is_closed:
        return redirect(
            "vehicle_trip_detail",
            trip.id
        )

    # =====================================================
    # POST
    # =====================================================

    if request.method == "POST":

        # Everything inside this block succeeds together.
        # If anything fails, nothing is saved.
        with transaction.atomic():

            # Claim the trip first so a double submit can't
            # record the sales / returned stock twice.
            claimed = VehicleTrip.objects.filter(
                pk=trip.pk,
                is_closed=False
            ).update(
                is_closed=True
            )

            if not claimed:
                return redirect(
                    "vehicle_trip_detail",
                    trip.id
                )

            validated_sales = []

            # =================================================
            # PROCESS EVERY PRODUCT
            # =================================================

            for item in trip.items.all():

                sale_customers = request.POST.getlist(
                    f"sale_customer_{item.id}[]"
                )

                sale_quantities = request.POST.getlist(
                    f"sale_qty_{item.id}[]"
                )

                sale_bonuses = request.POST.getlist(
                    f"sale_bonus_{item.id}[]"
                )

                sale_rates = request.POST.getlist(
                    f"sale_rate_{item.id}[]"
                )

                sale_payment_modes = request.POST.getlist(
                    f"sale_payment_mode_{item.id}[]"
                )

                product_sold = Decimal("0")
                product_bonus = Decimal("0")
                product_sales_amount = Decimal("0")

                # =================================================
                # VALIDATE SALES
                # =================================================

                for i in range(len(sale_quantities)):

                    # ---------------------------------------------
                    # QUANTITY
                    # ---------------------------------------------

                    try:

                        qty = Decimal(
                            sale_quantities[i] or "0"
                        )

                    except Exception:

                        raise RollbackAndRender(
                            "dealer_portal/vehicle_trip_close.html",
                            {
                                "trip": trip,
                                "customers": customers,
                                "error": (
                                    f"Invalid sale quantity "
                                    f"for {item.product.name}."
                                )
                            }
                        )

                    # ---------------------------------------------
                    # BONUS
                    # ---------------------------------------------

                    try:

                        bonus = Decimal(
                            sale_bonuses[i]
                            if (
                                i < len(sale_bonuses)
                                and sale_bonuses[i]
                            )
                            else "0"
                        )

                    except Exception:

                        raise RollbackAndRender(
                            "dealer_portal/vehicle_trip_close.html",
                            {
                                "trip": trip,
                                "customers": customers,
                                "error": (
                                    f"Invalid bonus quantity "
                                    f"for {item.product.name}."
                                )
                            }
                        )

                    # ---------------------------------------------
                    # RATE
                    # ---------------------------------------------

                    try:

                        rate = Decimal(
                            sale_rates[i]
                            if (
                                i < len(sale_rates)
                                and sale_rates[i]
                            )
                            else "0"
                        )

                    except Exception:

                        raise RollbackAndRender(
                            "dealer_portal/vehicle_trip_close.html",
                            {
                                "trip": trip,
                                "customers": customers,
                                "error": (
                                    f"Invalid rate "
                                    f"for {item.product.name}."
                                )
                            }
                        )

                    # ---------------------------------------------
                    # PAYMENT MODE
                    # ---------------------------------------------

                    payment_mode = (
                        sale_payment_modes[i]
                        if (
                            i < len(sale_payment_modes)
                            and sale_payment_modes[i]
                        )
                        else "CASH"
                    )

                    if payment_mode not in [
                        "CASH",
                        "FONEPAY",
                        "CREDIT"
                    ]:

                        raise RollbackAndRender(
                            "dealer_portal/vehicle_trip_close.html",
                            {
                                "trip": trip,
                                "customers": customers,
                                "error": (
                                    f"Invalid payment mode "
                                    f"for {item.product.name}."
                                )
                            }
                        )

                    # ---------------------------------------------
                    # NEGATIVE CHECK
                    # ---------------------------------------------

                    if qty < 0 or bonus < 0 or rate < 0:

                        raise RollbackAndRender(
                            "dealer_portal/vehicle_trip_close.html",
                            {
                                "trip": trip,
                                "customers": customers,
                                "error": (
                                    f"Negative values are not "
                                    f"allowed for {item.product.name}."
                                )
                            }
                        )

                    # ---------------------------------------------
                    # SKIP EMPTY ROW
                    # ---------------------------------------------

                    if qty <= 0 and bonus <= 0:
                        continue

                    # ---------------------------------------------
                    # CUSTOMER REQUIRED
                    # ---------------------------------------------

                    if (
                        i >= len(sale_customers)
                        or not sale_customers[i]
                    ):

                        raise RollbackAndRender(
                            "dealer_portal/vehicle_trip_close.html",
                            {
                                "trip": trip,
                                "customers": customers,
                                "error": (
                                    f"Please select a customer "
                                    f"for {item.product.name}."
                                )
                            }
                        )

                    customer = get_object_or_404(
                        DealerCustomer,
                        id=sale_customers[i],
                        dealer=dealer
                    )

                    # ---------------------------------------------
                    # IF NO SALE QTY, RATE = 0
                    # ---------------------------------------------

                    if qty <= 0:
                        rate = Decimal("0")

                    # ---------------------------------------------
                    # AMOUNT
                    # ---------------------------------------------

                    amount = qty * rate

                    # ---------------------------------------------
                    # STORE VALIDATED SALE
                    # ---------------------------------------------

                    validated_sales.append({
                        "item": item,
                        "customer": customer,
                        "quantity": qty,
                        "bonus_quantity": bonus,
                        "rate": rate,
                        "amount": amount,
                        "payment_mode": payment_mode,
                    })

                    product_sold += qty
                    product_bonus += bonus
                    product_sales_amount += amount

                # =================================================
                # OTHER QUANTITIES
                # =================================================

                try:

                    returned = Decimal(
                        request.POST.get(
                            f"return_{item.id}",
                            "0"
                        ) or "0"
                    )

                    breakage = Decimal(
                        request.POST.get(
                            f"breakage_{item.id}",
                            "0"
                        ) or "0"
                    )

                    leakage = Decimal(
                        request.POST.get(
                            f"leakage_{item.id}",
                            "0"
                        ) or "0"
                    )

                    sponsor = Decimal(
                        request.POST.get(
                            f"sponsor_{item.id}",
                            "0"
                        ) or "0"
                    )

                except Exception:

                    raise RollbackAndRender(
                        "dealer_portal/vehicle_trip_close.html",
                        {
                            "trip": trip,
                            "customers": customers,
                            "error": (
                                f"Invalid quantity entered "
                                f"for {item.product.name}."
                            )
                        }
                    )

                # =================================================
                # NEGATIVE CHECK
                # =================================================

                if (
                    returned < 0
                    or breakage < 0
                    or leakage < 0
                    or sponsor < 0
                ):

                    raise RollbackAndRender(
                        "dealer_portal/vehicle_trip_close.html",
                        {
                            "trip": trip,
                            "customers": customers,
                            "error": (
                                f"Quantities cannot be negative "
                                f"for {item.product.name}."
                            )
                        }
                    )

                # =================================================
                # TOTAL ACCOUNTED
                # =================================================

                total_accounted = (
                    product_sold
                    + product_bonus
                    + returned
                    + breakage
                    + leakage
                    + sponsor
                )

                # =================================================
                # MUST MATCH LOADED
                # =================================================

                if total_accounted != item.dispatch_qty:

                    raise RollbackAndRender(
                        "dealer_portal/vehicle_trip_close.html",
                        {
                            "trip": trip,
                            "customers": customers,
                            "error": (
                                f"{item.product.name}: "
                                f"Loaded = {item.dispatch_qty}, "
                                f"but accounted = {total_accounted}. "
                                f"Must match exactly."
                            )
                        }
                    )

                # =================================================
                # STORE CLOSE DATA
                # =================================================

                item._close_data = {
                    "sold_qty": product_sold,
                    "bonus_qty": product_bonus,
                    "return_qty": returned,
                    "breakage_qty": breakage,
                    "leakage_qty": leakage,
                    "sponsor_qty": sponsor,
                    "sales_amount": product_sales_amount,
                }

            # =====================================================
            # PAYMENT TOTALS
            # =====================================================
            #
            # CASH     -> physical cash
            # FONEPAY  -> digital payment
            # CREDIT   -> customer receivable
            #
            # Trip expenses are deducted ONLY from CASH.
            # =====================================================

            cash_sales = Decimal("0")
            fonepay_sales = Decimal("0")
            credit_sales = Decimal("0")

            for sale_data in validated_sales:

                amount = sale_data["amount"]
                payment_mode = sale_data["payment_mode"]

                if payment_mode == "CASH":

                    cash_sales += amount

                elif payment_mode == "FONEPAY":

                    fonepay_sales += amount

                elif payment_mode == "CREDIT":

                    credit_sales += amount

            # =====================================================
            # CREATE VEHICLE SALES
            # =====================================================

            for sale_data in validated_sales:

                item = sale_data["item"]
                customer = sale_data["customer"]
                qty = sale_data["quantity"]
                bonus = sale_data["bonus_quantity"]
                rate = sale_data["rate"]
                amount = sale_data["amount"]
                payment_mode = sale_data["payment_mode"]

                # Each payment split becomes a separate sale record.
                #
                # Example:
                # 2 CASH
                # 3 CREDIT
                #
                # creates two VehicleDispatchSale records.

                VehicleDispatchSale.objects.create(
                    dispatch=trip.dispatch,
                    customer=customer,
                    product=item.product,
                    quantity=qty,
                    bonus_quantity=bonus,
                    rate=rate,
                    amount=amount,
                    payment_mode=payment_mode
                )

            # =====================================================
            # CUSTOMER LEDGER
            # =====================================================
            #
            # Every sale to a customer appears in their ledger,
            # whatever the payment mode:
            #
            #   SALE     debit  = everything they bought on this trip
            #   PAYMENT  credit = the part paid in cash
            #   PAYMENT  credit = the part paid by Fonepay
            #
            # So the balance only goes up by the CREDIT part, but cash
            # and Fonepay sales are still visible. Bonus is recorded once
            # on the sale entry.

            record_trip_customer_ledger(trip, validated_sales)

            # =====================================================
            # UPDATE TRIP ITEMS
            # =====================================================

            for item in trip.items.all():

                data = item._close_data

                item.sold_qty = data["sold_qty"]
                item.bonus_qty = data["bonus_qty"]
                item.return_qty = data["return_qty"]
                item.breakage_qty = data["breakage_qty"]
                item.leakage_qty = data["leakage_qty"]
                item.sponsor_qty = data["sponsor_qty"]
                item.sales_amount = data["sales_amount"]

                item.save()

                # =================================================
                # RETURN STOCK
                # =================================================

                if data["return_qty"] > 0:

                    change_dealer_stock(
                        dealer,
                        item.product,
                        data["return_qty"]
                    )

                # =================================================
                # SPONSOR HISTORY
                # =================================================

                if data["sponsor_qty"] > 0:

                    DealerSponsor.objects.create(
                        dealer=dealer,
                        vehicle=trip.dispatch.vehicle,
                        vehicle_dispatch=trip.dispatch,
                        product=item.product,
                        quantity=data["sponsor_qty"],
                        sponsor_date=date.today(),
                        source="VEHICLE",
                        remarks=f"Trip {trip.trip_no}"
                    )

            # =====================================================
            # TRIP EXPENSES
            # =====================================================

            expense_categories = request.POST.getlist(
                "expense_category[]"
            )

            expense_descriptions = request.POST.getlist(
                "expense_description[]"
            )

            expense_amounts = request.POST.getlist(
                "expense_amount[]"
            )

            # If the form sends expense rows, all three lists
            # must have the same number of rows.

            if not (
                len(expense_categories)
                == len(expense_descriptions)
                == len(expense_amounts)
            ):

                raise RollbackAndRender(
                    "dealer_portal/vehicle_trip_close.html",
                    {
                        "trip": trip,
                        "customers": customers,
                        "error": "Invalid trip expense data."
                    }
                )

            validated_expenses = []

            allowed_categories = [
                "FUEL",
                "FOOD",
                "PARKING",
                "DRIVER",
                "LOADING",
                "REPAIR",
                "TOLL",
                "OTHER",
            ]

            # =====================================================
            # VALIDATE EACH EXPENSE
            # =====================================================

            for i in range(len(expense_amounts)):

                amount_text = (
                    expense_amounts[i]
                    if i < len(expense_amounts)
                    else "0"
                )

                if not amount_text:
                    amount_text = "0"

                # ---------------------------------------------
                # AMOUNT
                # ---------------------------------------------

                try:

                    amount = Decimal(
                        amount_text
                    )

                except Exception:

                    raise RollbackAndRender(
                        "dealer_portal/vehicle_trip_close.html",
                        {
                            "trip": trip,
                            "customers": customers,
                            "error": "Invalid expense amount."
                        }
                    )

                # ---------------------------------------------
                # NEGATIVE CHECK
                # ---------------------------------------------

                if amount < 0:

                    raise RollbackAndRender(
                        "dealer_portal/vehicle_trip_close.html",
                        {
                            "trip": trip,
                            "customers": customers,
                            "error": (
                                "Expense amount cannot be negative."
                            )
                        }
                    )

                # ---------------------------------------------
                # IGNORE ZERO EXPENSE ROW
                # ---------------------------------------------

                if amount == 0:
                    continue

                # ---------------------------------------------
                # CATEGORY
                # ---------------------------------------------

                category = (
                    expense_categories[i]
                    if i < len(expense_categories)
                    else "OTHER"
                )

                # ---------------------------------------------
                # DESCRIPTION
                # ---------------------------------------------

                description = (
                    expense_descriptions[i]
                    if i < len(expense_descriptions)
                    else ""
                )

                # ---------------------------------------------
                # CATEGORY VALIDATION
                # ---------------------------------------------

                if category not in allowed_categories:

                    raise RollbackAndRender(
                        "dealer_portal/vehicle_trip_close.html",
                        {
                            "trip": trip,
                            "customers": customers,
                            "error": "Invalid expense category."
                        }
                    )

                # ---------------------------------------------
                # STORE VALIDATED EXPENSE
                # ---------------------------------------------

                validated_expenses.append({
                    "category": category,
                    "description": description.strip(),
                    "amount": amount,
                })

            # =====================================================
            # TOTAL TRIP EXPENSE
            # =====================================================

            total_trip_expenses = sum(
                (
                    expense["amount"]
                    for expense in validated_expenses
                ),
                Decimal("0")
            )

            # =====================================================
            # NET CASH
            # =====================================================
            #
            # IMPORTANT:
            #
            # Net Cash = CASH SALES - TRIP EXPENSES
            #
            # Fonepay is NOT reduced.
            # Credit is NOT reduced.
            #
            # =====================================================

            net_cash = (
                cash_sales
                - total_trip_expenses
            )

            # =====================================================
            # CREATE TRIP EXPENSES
            # =====================================================

            for expense_data in validated_expenses:

                TripExpense.objects.create(
                    trip=trip,
                    category=expense_data["category"],
                    description=expense_data["description"],
                    amount=expense_data["amount"],
                    created_by=request.user,
                )

            # =====================================================
            # CLOSE TRIP
            # =====================================================

            trip.is_closed = True
            trip.save()

        # =====================================================
        # SUCCESS
        # =====================================================

        return redirect(
            "vehicle_trip_detail",
            trip.id
        )

    # =========================================================
    # GET
    # =========================================================

    return render(
        request,
        "dealer_portal/vehicle_trip_close.html",
        {
            "trip": trip,
            "customers": customers
        }
    )


@dealer_required('SPONSOR', 'can_view')
def sponsor_list(request):

    profile = request.dealer_profile

    sponsors = (
        DealerSponsor.objects
        .filter(dealer=profile.dealer)
        .select_related(
            'vehicle',
            'customer',
            'product'
        )
        .order_by('-id')
    )

    # =====================================================
    # SEARCH
    # =====================================================

    search = request.GET.get('search', '').strip()

    if search:
        sponsors = sponsors.filter(
            Q(customer__name__icontains=search) |
            Q(vehicle__vehicle_no__icontains=search) |
            Q(product__name__icontains=search) |
            Q(source__icontains=search)
        )

    # =====================================================
    # PAGINATION
    # =====================================================

    paginator = Paginator(sponsors, 15)

    page_number = request.GET.get('page')

    sponsors = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/sponsor_list.html',
        {
            'sponsors': sponsors,
            'paginator': paginator,
            'search': search,
        }
    )


def _dealer_sponsor_form_view(request, sponsor=None):
    """Create or edit a sponsor the dealer gives from their own stock.

    Editing first puts the old quantity back, then takes the new one,
    so only the difference really moves."""

    dealer = request.dealer

    form = DealerSponsorForm(
        request.POST or None,
        instance=sponsor,
        dealer=dealer,
    )

    context = {
        "form": form,
        "title": "Edit Sponsor" if sponsor else "Give Sponsor",
        "sponsor": sponsor,
    }

    if request.method == "POST" and form.is_valid():

        old = None

        if sponsor is not None:
            old = (
                DealerSponsor.objects
                .filter(pk=sponsor.pk)
                .values_list("product_id", "quantity")
                .first()
            )

        item = form.save(commit=False)
        item.dealer = dealer
        item.source = "DEALER"

        try:

            with transaction.atomic():

                if old:
                    change_dealer_stock(
                        dealer,
                        Product.objects.get(pk=old[0]),
                        old[1],
                    )

                change_dealer_stock(
                    dealer,
                    item.product,
                    -item.quantity
                )

                item.save()

        except InsufficientStock as e:

            context["error"] = str(e)

            return render(
                request,
                "dealer_portal/sponsor_create.html",
                context
            )

        messages.success(
            request,
            f"Sponsor saved: {item.quantity} of {item.product.name}."
        )

        return redirect("sponsor_list")

    return render(
        request,
        "dealer_portal/sponsor_create.html",
        context
    )


@dealer_required('SPONSOR', 'can_add')
def sponsor_create(request):

    return _dealer_sponsor_form_view(request)


@dealer_required('SPONSOR', 'can_edit')
def sponsor_edit(request, pk):

    sponsor = get_object_or_404(
        DealerSponsor,
        pk=pk,
        dealer=request.dealer,
        source="DEALER",
    )

    return _dealer_sponsor_form_view(request, sponsor)


@require_POST
@dealer_required('SPONSOR', 'can_delete')
def sponsor_delete(request, pk):
    """Delete a sponsor given from the portal and put the goods back in
    the dealer's stock. Vehicle-trip sponsors belong to the trip and are
    not deleted here."""

    sponsor = get_object_or_404(
        DealerSponsor,
        pk=pk,
        dealer=request.dealer,
        source="DEALER",
    )

    with transaction.atomic():

        change_dealer_stock(
            request.dealer,
            sponsor.product,
            sponsor.quantity
        )

        sponsor.delete()

    messages.success(
        request,
        f"Sponsor deleted; {sponsor.quantity} of {sponsor.product.name} "
        f"is back in your stock."
    )

    return redirect("sponsor_list")


@dealer_required('REPORT', 'can_view')
def dealer_sales_report(request):

    profile = request.dealer_profile

    sales = (
        DealerSale.objects
        .filter(dealer=profile.dealer)
        .select_related('customer')
        .order_by('-sale_date', '-id')
    )

    # =====================================================
    # SEARCH
    # =====================================================

    search = request.GET.get('search', '').strip()

    if search:
        sales = sales.filter(
            Q(invoice_no__icontains=search) |
            Q(customer__name__icontains=search) |
            Q(customer__phone__icontains=search)
        )

    # =====================================================
    # DATE FILTER
    # =====================================================

    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()

    if date_from:
        sales = sales.filter(
            sale_date__gte=date_from
        )

    if date_to:
        sales = sales.filter(
            sale_date__lte=date_to
        )

    # =====================================================
    # GRAND TOTAL
    # Calculate BEFORE pagination
    # =====================================================

    total_sales = (
        sales.aggregate(
            total=Sum('total_amount')
        )['total'] or 0
    )

    total_paid = (
        sales.aggregate(
            total=Sum('paid_amount')
        )['total'] or 0
    )

    total_due = (
        sales.aggregate(
            total=Sum('due_amount')
        )['total'] or 0
    )

    # =====================================================
    # PAGINATION
    # =====================================================

    paginator = Paginator(sales, 15)

    page_number = request.GET.get('page')

    sales = paginator.get_page(page_number)

    return render(
        request,
        'dealer_portal/sales_report.html',
        {
            'sales': sales,
            'total_sales': total_sales,
            'total_paid': total_paid,
            'total_due': total_due,
            'paginator': paginator,
            'search': search,
            'date_from': date_from,
            'date_to': date_to,
        }
    )

@dealer_required('STOCK', 'can_view')
def dealer_stock_report(request):

    profile = request.dealer_profile

    stocks = (
        DealerStock.objects
        .filter(dealer=profile.dealer)
        .select_related('product')
        .order_by('product__name')
    )

    # =====================================================
    # SEARCH
    # =====================================================

    search = request.GET.get('search', '').strip()

    if search:
        stocks = stocks.filter(
            Q(product__name__icontains=search)
        )

    # =====================================================
    # SUMMARY
    # =====================================================

    total_products = stocks.count()

    low_stock_count = sum(
        1
        for stock in stocks
        if stock.quantity <= stock.product.minimum_stock
    )

    available_count = total_products - low_stock_count

    return render(
        request,
        'dealer_portal/stock_report.html',
        {
            'stocks': stocks,
            'search': search,
            'total_products': total_products,
            'low_stock_count': low_stock_count,
            'available_count': available_count,
        }
    )

@dealer_required('COMPANY_ACCOUNT', 'can_add')
def company_payment_create(request):

    profile = request.dealer_profile

    dealer = profile.dealer

    form = DealerPortalPaymentForm(
        request.POST or None
    )

    if request.method == 'POST' and form.is_valid():

        payment = form.save(commit=False)
        payment.dealer = dealer
        payment.created_by = request.user
        payment.source = 'DEALER'
        payment.status = 'PENDING'
        payment.save()

        notify_company(
            kind='DEALER_PAYMENT',
            module='PAYMENT',
            title=(
                f'{dealer.name} says they paid Rs. {payment.amount:.2f} '
                '- please confirm'
            ),
            message=(
                f'Date: {payment.payment_date}\n'
                f'Mode: {payment.get_payment_mode_display()}\n'
                f'Reference: {payment.reference_no or "-"}\n'
                f'Remarks: {payment.remarks or "-"}'
            ),
            url=reverse('dealer_payment_list') + '?status=PENDING',
            dealer=dealer,
            needs_attention=True,
        )

        messages.success(
            request,
            f'Payment of Rs. {payment.amount} sent to the company for '
            f'confirmation. It will reduce your balance once confirmed.'
        )

        return redirect(
            'company_ledger'
        )

    return render(
        request,
        'dealer_portal/company_payment_form.html',
        {
            'form': form,
            'dealer': dealer,
        }
    )


@dealer_required('COMPANY_ACCOUNT', 'can_view')
def company_ledger(request):

    dealer = request.dealer

    fy, date_from, date_to = report_period(request)

    opening, rows, totals = dealer_ledger_service.dealer_ledger(
        dealer, date_from, date_to
    )

    # The dealer's own payments that are waiting or were rejected, so
    # they can see why their balance hasn't changed.
    unconfirmed = list(
        DealerPayment.objects
        .filter(dealer=dealer, status__in=('PENDING', 'REJECTED'))
        .order_by('-payment_date', '-id')[:20]
    )

    return render(
        request,
        'dealer_portal/company_ledger.html',
        {
            'dealer': dealer,
            'opening': opening,
            'rows': rows,
            'totals': totals,
            'period': (date_from, date_to),
            'unconfirmed': unconfirmed,
            'outstanding': dealer_ledger_service.dealer_balance(dealer),
        }
    )


@dealer_required('REPORT', 'can_view')
def dealer_overall_report(request):

    # ==========================================================
    # GET DEALER
    # ==========================================================

    profile = request.dealer_profile

    dealer = profile.dealer

    # ==========================================================
    # DATE FILTER
    # ==========================================================

    today = timezone.localdate()

    from_date = request.GET.get("from_date")
    to_date = request.GET.get("to_date")

    # Default = current month
    if not from_date:
        from_date = today.replace(day=1).isoformat()

    if not to_date:
        to_date = today.isoformat()

    # ==========================================================
    # DEALER SALES
    # ==========================================================

    dealer_sales_qs = DealerSale.objects.filter(
        dealer=dealer,
        sale_date__range=[from_date, to_date]
    )

    dealer_sales = (
        dealer_sales_qs.aggregate(
            total=Sum("total_amount")
        )["total"]
        or Decimal("0")
    )

    dealer_sale_count = dealer_sales_qs.count()

    # ==========================================================
    # VEHICLE SALES
    # ==========================================================

    vehicle_sales_qs = VehicleDispatchSale.objects.filter(
        dispatch__dealer=dealer,
        created_at__date__range=[from_date, to_date]
    )

    vehicle_sales = (
        vehicle_sales_qs.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0")
    )

    vehicle_sale_count = vehicle_sales_qs.count()

    # ==========================================================
    # TOTAL SALES
    # ==========================================================

    total_sales = dealer_sales + vehicle_sales

    # ==========================================================
    # CUSTOMER PAYMENTS
    # ==========================================================

    customer_payments_qs = DealerCustomerPayment.objects.filter(
    dealer=dealer,
    payment_date__range=[from_date, to_date]
    )

    customer_payments = (
        customer_payments_qs.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0")
    )

    # ==========================================================
    # CUSTOMER OUTSTANDING
    #
    # This is CURRENT outstanding, not limited by date filter.
    # ==========================================================

    customer_outstanding = (
        DealerSale.objects.filter(
            dealer=dealer
        ).aggregate(
            total=Sum("due_amount")
        )["total"]
        or Decimal("0")
    )

    # ==========================================================
    # EXPENSES
    # ==========================================================

    expenses_qs = DealerExpense.objects.filter(
        dealer=dealer,
        expense_date__range=[from_date, to_date]
    )

    total_expenses = (
        expenses_qs.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0")
    )

    expense_count = expenses_qs.count()

    # ==========================================================
    # EXPENSE BY CATEGORY
    # ==========================================================

    expense_categories = (
        expenses_qs
        .values("category")
        .annotate(
            total=Sum("amount")
        )
        .order_by("-total")
    )

    # ==========================================================
    # COMPANY PAYMENTS
    # ==========================================================

    company_payments_qs = dealer_ledger_service.confirmed_payments(
        dealer
    ).filter(
        payment_date__range=[from_date, to_date]
    )

    paid_to_company = (
        company_payments_qs.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0")
    )

    company_payment_count = company_payments_qs.count()

    # ==========================================================
    # COMPANY ACCOUNT - current balance from the shared ledger.
    # ==========================================================

    company_payable = dealer_ledger_service.dealer_balance(dealer)

    # ==========================================================
    # COMPANY DISPATCHES
    # ==========================================================

    dispatches_qs = Dispatch.objects.filter(
        dealer=dealer,
        dispatch_date__range=[from_date, to_date]
    )

    dispatch_count = dispatches_qs.count()

    dispatch_value = (
        dispatches_qs.aggregate(
            total=Sum("total_amount")
        )["total"]
        or Decimal("0")
    )

    # ==========================================================
    # SALES RETURNS
    # ==========================================================

    returns_qs = DealerSalesReturn.objects.filter(
        dealer=dealer
    )

    # Use created_at for the period if the model has it.
    # If your return model uses return_date instead,
    # change created_at__date below to return_date.
    returns_period_qs = returns_qs.filter(
        created_at__date__range=[from_date, to_date]
    )

    total_returns = (
        returns_period_qs.aggregate(
            total=Sum("total_return_amount")
        )["total"]
        or Decimal("0")
    )

    return_count = returns_period_qs.count()

    # ==========================================================
    # VEHICLE TRIPS
    # ==========================================================

    vehicle_trips_qs = VehicleTrip.objects.filter(
        dispatch__dealer=dealer
    )

    vehicle_trip_count = vehicle_trips_qs.filter(
    dispatch_time__date__range=[from_date, to_date]
    ).count()
    # ==========================================================
    # BREAKAGE
    # ==========================================================

    breakage_qty = (
        VehicleTripItem.objects.filter(
            trip__dispatch__dealer=dealer,
            trip__dispatch_time__date__range=[from_date, to_date]
        ).aggregate(
            total=Sum("breakage_qty")
        )["total"]
        or Decimal("0")
    )

    # ==========================================================
    # LEAKAGE
    # ==========================================================

    leakage_qty = (
        VehicleTripItem.objects.filter(
            trip__dispatch__dealer=dealer,
            trip__dispatch_time__date__range=[from_date, to_date]
        ).aggregate(
            total=Sum("leakage_qty")
        )["total"]
        or Decimal("0")
    )

    # ==========================================================
    # STOCK
    #
    # Current stock, not date filtered.
    # ==========================================================

    total_products = DealerStock.objects.filter(
        dealer=dealer
    ).count()

    total_stock_qty = (
        DealerStock.objects.filter(
            dealer=dealer
        ).aggregate(
            total=Sum("quantity")
        )["total"]
        or Decimal("0")
    )

    # ==========================================================
    # VEHICLES
    # ==========================================================

    total_vehicles = DealerVehicle.objects.filter(
        dealer=dealer
    ).count()

    # ==========================================================
    # NET OPERATING RESULT
    #
    # Sales - Expenses - Returns
    #
    # Customer payments are NOT added here because payments
    # are collections against sales, not additional sales.
    # ==========================================================

    net_sales_after_returns = total_sales - total_returns

    estimated_net_result = (
        net_sales_after_returns - total_expenses
    )

    # ==========================================================
    # RECENT DEALER SALES
    # ==========================================================

    recent_sales = (
        DealerSale.objects.filter(
            dealer=dealer
        )
        .select_related("customer")
        .order_by("-sale_date", "-id")[:10]
    )

    # ==========================================================
    # RECENT CUSTOMER PAYMENTS
    # ==========================================================

    recent_customer_payments = (
    DealerCustomerPayment.objects
    .filter(
        dealer=dealer,
        payment_date__range=[from_date, to_date]
    )
    .select_related("customer")
    .order_by("-payment_date", "-id")[:10]
)

    # ==========================================================
    # RECENT COMPANY PAYMENTS
    # ==========================================================

    recent_company_payments = (
        DealerPayment.objects.filter(
            dealer=dealer
        )
        .order_by("-payment_date", "-id")[:10]
    )

    # ==========================================================
    # RECENT EXPENSES
    # ==========================================================

    recent_expenses = (
        DealerExpense.objects.filter(
            dealer=dealer
        )
        .order_by("-expense_date", "-id")[:10]
    )

    # ==========================================================
    # CONTEXT
    # ==========================================================

    context = {

        "dealer": dealer,

        # Dates
        "from_date": from_date,
        "to_date": to_date,

        # Sales
        "dealer_sales": dealer_sales,
        "vehicle_sales": vehicle_sales,
        "total_sales": total_sales,

        "dealer_sale_count": dealer_sale_count,
        "vehicle_sale_count": vehicle_sale_count,

        # Customer
        "customer_payments": customer_payments,
        "customer_outstanding": customer_outstanding,

        # Expenses
        "total_expenses": total_expenses,
        "expense_count": expense_count,
        "expense_categories": expense_categories,

        # Company
        "paid_to_company": paid_to_company,
        "company_payment_count": company_payment_count,

        "company_payable": company_payable,

        # Dispatch
        "dispatch_count": dispatch_count,
        "dispatch_value": dispatch_value,

        # Returns
        "total_returns": total_returns,
        "return_count": return_count,

        # Vehicle
        "vehicle_trip_count": vehicle_trip_count,
        "breakage_qty": breakage_qty,
        "leakage_qty": leakage_qty,

        # Stock
        "total_products": total_products,
        "total_stock_qty": total_stock_qty,
        "total_vehicles": total_vehicles,

        # Result
        "net_sales_after_returns": net_sales_after_returns,
        "estimated_net_result": estimated_net_result,

        # Recent data
        "recent_sales": recent_sales,
        "recent_customer_payments": recent_customer_payments,
        "recent_company_payments": recent_company_payments,
        "recent_expenses": recent_expenses,
    }

    return render(
        request,
        "dealer_portal/overall_report.html",
        context
    )


# =====================================================
# DAILY REPORT
# =====================================================

@dealer_required('REPORT', 'can_view')
def daily_report(request):
    """Preview the daily report exactly as it is emailed, for any day,
    and send it again by hand."""

    from django.template.loader import render_to_string
    from django.utils.dateparse import parse_date as _parse

    from .models import DailyReportLog

    dealer = request.dealer
    day = _parse(request.GET.get("date") or request.POST.get("date") or "") or timezone.localdate()

    if request.method == "POST":

        log = send_daily_report(dealer, day, trigger="MANUAL", user=request.user)

        if log.status == "SENT":
            messages.success(request, f"Report for {day:%d %b %Y} emailed to {', '.join(dealer.report_email_list)}.")
        elif log.status == "FAILED":
            messages.error(request, f"Email failed: {log.error}")
        else:
            messages.warning(request, "No report emails are set for your dealer. Ask the company to add them.")

        return redirect(f"{reverse('dealer_daily_report')}?date={day:%Y-%m-%d}")

    report = build_daily_report(dealer, day)

    return render(request, "dealer_portal/daily_report.html", {
        "day": day,
        "report": report,
        "email_html": render_to_string("dealer_portal/email/daily_report.html", {"r": report}),
        "recipients": dealer.report_email_list,
        "logs": DailyReportLog.objects.filter(dealer=dealer).select_related("sent_by")[:15],
    })
