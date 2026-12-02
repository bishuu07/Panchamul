import json
from decimal import Decimal

from django.db.models import F, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from accounts.decorators import company_required
from panchamul.atomic import RollbackAndRender, atomic_view
from inventory.models import Product
from inventory.stock import InsufficientStock, change_product_stock

from .forms import CustomerForm, CustomerPaymentForm, SaleForm, SalesReturnForm
from .models import (
    Customer,
    CustomerLedger,
    CustomerPayment,
    Sale,
    SaleItem,
    SalesReturn,
    SalesReturnItem,
)


@company_required('SALES', 'can_view')
def customer_list(request):

    customers = Customer.objects.all().order_by(
        '-id'
    )

    return render(
        request,
        'sales/customer_list.html',
        {
            'customers': customers
        }
    )


@company_required('SALES', 'can_add')
def customer_create(request):

    form = CustomerForm(
        request.POST or None
    )

    if form.is_valid():

        form.save()

        return redirect(
            'customer_list'
        )

    return render(
        request,
        'sales/customer_create.html',
        {
            'form': form
        }
    )

@company_required('SALES', 'can_edit')
def customer_edit(request, pk):

    customer = get_object_or_404(
        Customer,
        pk=pk
    )

    form = CustomerForm(
        request.POST or None,
        instance=customer
    )

    if form.is_valid():

        form.save()

        return redirect(
            'customer_list'
        )

    return render(
        request,
        'sales/customer_create.html',
        {
            'form': form
        }
    )


@company_required('SALES', 'can_view')
def sale_list(request):

    sales = Sale.objects.select_related(
        'customer'
    ).order_by(
        '-id'
    )

    return render(
        request,
        'sales/sale_list.html',
        {
            'sales': sales
        }
    )
@company_required('SALES', 'can_add')
@atomic_view
def sale_create(request):

    form = SaleForm(
        request.POST or None
    )

    products = (
        Product.objects
        .filter(is_active=True)
        .order_by("name")
    )

    if request.method == "POST":

        if form.is_valid():

            items_json = request.POST.get(
                "items_json",
                ""
            )

            if not items_json:

                return render(
                    request,
                    "sales/sale_create.html",
                    {
                        "form": form,
                        "products": products,
                        "error":
                            "Add at least one product."
                    }
                )

            try:

                items = json.loads(
                    items_json
                )

            except json.JSONDecodeError:

                return render(
                    request,
                    "sales/sale_create.html",
                    {
                        "form": form,
                        "products": products,
                        "error":
                            "Invalid product data."
                    }
                )

            if not items:

                return render(
                    request,
                    "sales/sale_create.html",
                    {
                        "form": form,
                        "products": products,
                        "error":
                            "Add at least one product."
                    }
                )


            # ==========================================
            # SALE / INVOICE DATA
            # ==========================================

            sale = form.save(
                commit=False
            )

            sale.created_by = request.user


            # Make sure invoice/reference exists

            invoice_no = (
                sale.invoice_no
                or ""
            ).strip()


            if not invoice_no:

                return render(
                    request,
                    "sales/sale_create.html",
                    {
                        "form": form,
                        "products": products,
                        "error":
                            "Invoice number is required."
                    }
                )


            # ==========================================
            # VALIDATE PRODUCTS + STOCK FIRST
            # ==========================================

            total_amount = Decimal("0")

            total_bonus = Decimal("0")


            validated_items = []


            for item in items:

                product_id = item.get(
                    "product"
                )

                qty = Decimal(
                    str(
                        item.get(
                            "quantity",
                            0
                        )
                    )
                )

                bonus_qty = Decimal(
                    str(
                        item.get(
                            "bonus_quantity",
                            0
                        )
                    )
                )

                rate = Decimal(
                    str(
                        item.get(
                            "rate",
                            0
                        )
                    )
                )


                # --------------------------------------
                # Validate quantities
                # --------------------------------------

                if qty < 0:

                    return render(
                        request,
                        "sales/sale_create.html",
                        {
                            "form": form,
                            "products": products,
                            "error":
                                "Sale quantity cannot be negative."
                        }
                    )


                if bonus_qty < 0:

                    return render(
                        request,
                        "sales/sale_create.html",
                        {
                            "form": form,
                            "products": products,
                            "error":
                                "Bonus quantity cannot be negative."
                        }
                    )


                if rate < 0:

                    return render(
                        request,
                        "sales/sale_create.html",
                        {
                            "form": form,
                            "products": products,
                            "error":
                                "Rate cannot be negative."
                        }
                    )


                if qty <= 0 and bonus_qty <= 0:

                    continue


                product = get_object_or_404(
                    Product,
                    id=product_id,
                    is_active=True
                )


                # ======================================
                # IMPORTANT:
                # SALE + BONUS BOTH CONSUME STOCK
                # ======================================

                total_required = (
                    qty +
                    bonus_qty
                )


                if product.current_stock < total_required:

                    return render(
                        request,
                        "sales/sale_create.html",
                        {
                            "form": form,
                            "products": products,
                            "error": (
                                f"Insufficient stock "
                                f"for {product.name}. "
                                f"Available: "
                                f"{product.current_stock}, "
                                f"Required: "
                                f"{total_required}"
                            )
                        }
                    )


                # ======================================
                # MONEY:
                # BONUS IS FREE
                # ======================================

                amount = (
                    qty *
                    rate
                )


                total_amount += amount

                total_bonus += bonus_qty


                validated_items.append(
                    {
                        "product": product,
                        "quantity": qty,
                        "bonus_quantity": bonus_qty,
                        "rate": rate,
                        "amount": amount,
                        "total_required": total_required
                    }
                )


            if not validated_items:

                return render(
                    request,
                    "sales/sale_create.html",
                    {
                        "form": form,
                        "products": products,
                        "error":
                            "Add at least one valid product."
                    }
                )


            # ==========================================
            # SAVE SALE
            # ==========================================

            sale.save()


            # ==========================================
            # CREATE SALE ITEMS
            # ==========================================

            for item in validated_items:

                product = item["product"]

                qty = item["quantity"]

                bonus_qty = item["bonus_quantity"]

                rate = item["rate"]

                amount = item["amount"]

                total_required = item["total_required"]


                SaleItem.objects.create(

                    sale=sale,

                    product=product,

                    quantity=qty,

                    bonus_quantity=bonus_qty,

                    rate=rate,

                    amount=amount

                )


                # ======================================
                # DEDUCT SALE + BONUS
                # ======================================

                try:

                    change_product_stock(
                        product,
                        -total_required,
                        entry={
                            'date': sale.sale_date,
                            'txn_type': 'SALE',
                            'reference': f'Sale invoice {sale.invoice_no} ({sale.customer})',
                            'user': request.user,
                            'source': sale,
                        }
                    )

                except InsufficientStock as e:

                    raise RollbackAndRender(
                        "sales/sale_create.html",
                        {
                            "form": form,
                            "products": products,
                            "error": str(e)
                        }
                    )


            # ==========================================
            # SALE TOTALS
            # ==========================================

            sale.total_amount = (
                total_amount
            )

            sale.due_amount = (
                total_amount -
                sale.paid_amount
            )


            if sale.due_amount <= 0:

                sale.status = "PAID"

            elif sale.paid_amount > 0:

                sale.status = "PARTIAL"

            else:

                sale.status = "UNPAID"


            sale.save()


            # ==========================================
            # CUSTOMER LEDGER - SALE
            # ==========================================

            last_entry = (
                CustomerLedger.objects
                .filter(
                    customer=sale.customer
                )
                .order_by("-id")
                .first()
            )


            previous_balance = (

                last_entry.balance

                if last_entry

                else Decimal("0")

            )


            sale_balance = (
                previous_balance +
                total_amount
            )


            CustomerLedger.objects.create(

                customer=sale.customer,

                entry_type="SALE",

                debit=total_amount,

                credit=Decimal("0"),

                bonus_quantity=total_bonus,

                balance=sale_balance,

                # IMPORTANT
                reference=invoice_no,

                remarks="Company Sale"

            )


            # ==========================================
            # CUSTOMER LEDGER - PAYMENT
            # ==========================================

            if sale.paid_amount > 0:

                payment_balance = (
                    sale_balance -
                    sale.paid_amount
                )


                CustomerLedger.objects.create(

                    customer=sale.customer,

                    entry_type="PAYMENT",

                    debit=Decimal("0"),

                    credit=sale.paid_amount,

                    bonus_quantity=Decimal("0"),

                    balance=payment_balance,

                    # IMPORTANT
                    reference=invoice_no,

                    remarks="Company Sale Payment"

                )


                sale.due_amount = (
                    payment_balance
                )

                sale.save(
                    update_fields=[
                        "due_amount"
                    ]
                )


            else:

                sale.due_amount = (
                    sale_balance
                )

                sale.save(
                    update_fields=[
                        "due_amount"
                    ]
                )


            return redirect(
                "sale_list"
            )


    return render(
        request,
        "sales/sale_create.html",
        {
            "form": form,
            "products": products
        }
    )


@company_required('PAYMENT', 'can_add')
def customer_payment_create(request):

    form = CustomerPaymentForm(
        request.POST or None
    )

    if form.is_valid():

        payment = form.save(
            commit=False
        )

        payment.created_by = request.user

        payment.save()

        last_ledger = CustomerLedger.objects.filter(
            customer=payment.customer
        ).order_by(
            '-id'
        ).first()

        balance = (
            last_ledger.balance
            if last_ledger
            else Decimal('0')
        )

        balance -= payment.amount

        CustomerLedger.objects.create(
            customer=payment.customer,
            entry_type='PAYMENT',
            debit=Decimal('0'),
            credit=payment.amount,
            balance=balance,
            reference=f'PAY-{payment.id}'
        )

        return redirect(
            'customer_payment_list'
        )

    return render(
        request,
        'sales/customer_payment_create.html',
        {
            'form': form
        }
    )


@company_required('PAYMENT', 'can_view')
def customer_payment_list(request):

    payments = CustomerPayment.objects.select_related(
        'customer'
    ).order_by(
        '-id'
    )

    return render(
        request,
        'sales/customer_payment_list.html',
        {
            'payments': payments
        }
    )


@company_required('SALES', 'can_view')
def customer_ledger_list(request):

    customers = Customer.objects.all()

    data = []

    for customer in customers:

        debit = CustomerLedger.objects.filter(
            customer=customer
        ).aggregate(
            total=Sum('debit')
        )['total'] or 0

        credit = CustomerLedger.objects.filter(
            customer=customer
        ).aggregate(
            total=Sum('credit')
        )['total'] or 0

        balance = debit - credit

        data.append({

            'customer': customer,
            'debit': debit,
            'credit': credit,
            'balance': balance

        })

    return render(
        request,
        'sales/customer_ledger_list.html',
        {
            'data': data
        }
    )

@company_required('SALES', 'can_view')
def customer_ledger_detail(request, customer_id):

    customer = get_object_or_404(
        Customer,
        id=customer_id
    )

    ledgers = (
        CustomerLedger.objects
        .filter(customer=customer)
        .order_by("id")
    )

    total_debit = sum(
        (
            row.debit
            for row in ledgers
        ),
        Decimal("0")
    )

    total_credit = sum(
        (
            row.credit
            for row in ledgers
        ),
        Decimal("0")
    )

    total_bonus = sum(
        (
            row.bonus_quantity
            for row in ledgers
        ),
        Decimal("0")
    )

    last_entry = ledgers.last()

    balance = (
        last_entry.balance
        if last_entry
        else Decimal("0")
    )

    return render(
        request,
        "sales/customer_ledger_detail.html",
        {
            "customer": customer,
            "ledgers": ledgers,
            "total_debit": total_debit,
            "total_credit": total_credit,
            "total_bonus": total_bonus,
            "balance": balance,
        }
    )


@company_required('SALES', 'can_view')
def customer_outstanding_report(request):

    customers = Customer.objects.all()

    data = []

    grand_total = Decimal('0')

    for customer in customers:

        debit = CustomerLedger.objects.filter(
            customer=customer
        ).aggregate(
            total=Sum('debit')
        )['total'] or Decimal('0')

        credit = CustomerLedger.objects.filter(
            customer=customer
        ).aggregate(
            total=Sum('credit')
        )['total'] or Decimal('0')

        balance = debit - credit

        if balance > 0:

            data.append({

                'customer': customer,
                'balance': balance

            })

            grand_total += balance

    return render(
        request,
        'sales/customer_outstanding_report.html',
        {
            'data': data,
            'grand_total': grand_total
        }
    )


@company_required('SALES', 'can_view')
def sales_return_list(request):

    returns = SalesReturn.objects.select_related(
        'customer',
        'sale'
    ).order_by(
        '-id'
    )

    return render(
        request,
        'sales/sales_return_list.html',
        {
            'returns': returns
        }
    )


@company_required('SALES', 'can_add')
def sales_return_create(request):

    form = SalesReturnForm(
        request.POST or None
    )

    if request.method == 'POST':

        if form.is_valid():

            items_json = request.POST.get(
                'items_json',
                ''
            )

            if not items_json:

                return render(
                    request,
                    'sales/sales_return_create.html',
                    {
                        'form': form,
                        'error':
                        'Add at least one return item.'
                    }
                )

            try:

                items = json.loads(
                    items_json
                )

            except json.JSONDecodeError:

                return render(
                    request,
                    'sales/sales_return_create.html',
                    {
                        'form': form,
                        'error': 'Invalid return data.'
                    }
                )

            return _create_sales_return(request, form, items)

    return render(
        request,
        'sales/sales_return_create.html',
        {
            'form': form
        }
    )


@atomic_view
def _create_sales_return(request, form, items):
    """Body of sales_return_create; runs inside one transaction."""

    sales_return = form.save(
        commit=False
    )

    sales_return.customer = (
        sales_return.sale.customer
    )

    sales_return.created_by = (
        request.user
    )

    sales_return.save()

    total_amount = Decimal('0')

    for item in items:

        # Only items that belong to the selected sale.
        sale_item = (
            SaleItem.objects
            .select_related('product')
            .filter(
                id=item.get('sale_item'),
                sale=sales_return.sale
            )
            .first()
        )

        if sale_item is None:

            raise RollbackAndRender(
                'sales/sales_return_create.html',
                {
                    'form': form,
                    'error': 'Invalid sale item selected.'
                }
            )

        return_qty = Decimal(
            str(item['quantity'])
        )

        available_qty = (
            sale_item.quantity -
            sale_item.returned_qty
        )

        if return_qty <= 0 or return_qty > available_qty:

            raise RollbackAndRender(
                'sales/sales_return_create.html',
                {
                    'form': form,
                    'error':
                    f'Return exceeds sold quantity '
                    f'for {sale_item.product.name}'
                }
            )

        amount = (
            return_qty *
            sale_item.rate
        )

        total_amount += amount

        SalesReturnItem.objects.create(
            sales_return=sales_return,
            product=sale_item.product,
            quantity=return_qty,
            rate=sale_item.rate,
            amount=amount
        )

        # Update returned qty. The WHERE clause re-checks the limit in
        # the database so concurrent returns can't over-return.
        updated = SaleItem.objects.filter(
            pk=sale_item.pk,
            returned_qty__lte=F('quantity') - return_qty
        ).update(
            returned_qty=F('returned_qty') + return_qty
        )

        if not updated:

            raise RollbackAndRender(
                'sales/sales_return_create.html',
                {
                    'form': form,
                    'error':
                    f'Return exceeds sold quantity '
                    f'for {sale_item.product.name}'
                }
            )

        # increase stock

        change_product_stock(
            sale_item.product,
            return_qty,
            entry={
                'date': sales_return.return_date,
                'txn_type': 'SALE_RETURN',
                'reference': f'Sales return {sales_return.return_no} '
                             f'(invoice {sales_return.sale.invoice_no})',
                'user': request.user,
                'source': sales_return,
            }
        )

    sales_return.total_amount = (
        total_amount
    )

    sales_return.save()

    # Ledger Entry

    last_ledger = CustomerLedger.objects.filter(
        customer=sales_return.customer
    ).order_by(
        '-id'
    ).first()

    balance = (
        last_ledger.balance
        if last_ledger
        else Decimal('0')
    )

    balance -= total_amount

    CustomerLedger.objects.create(
        customer=sales_return.customer,
        entry_type='SALES_RETURN',
        debit=Decimal('0'),
        credit=total_amount,
        balance=balance,
        reference=sales_return.return_no
    )

    return redirect(
        'sales_return_list'
    )


@company_required('SALES', 'can_view')
def sale_items_json(request, sale_id):

    items = SaleItem.objects.filter(
        sale_id=sale_id
    )

    data = []

    for item in items:

        available_return = (
            item.quantity -
            item.returned_qty
        )

        data.append({
            'id': item.id,
            'product': item.product.name,
            'quantity': float(item.quantity),
            'returned_qty': float(item.returned_qty),
            'available_return': float(available_return),
            'rate': float(item.rate)
        })

    return JsonResponse(
        data,
        safe=False
    )

# =====================================================
# COMPANY SPONSOR (free goods given by the company)
# =====================================================

from django.contrib import messages  # noqa: E402
from django.db import transaction  # noqa: E402
from django.db.models import Q  # noqa: E402
from django.views.decorators.http import require_POST  # noqa: E402

from fiscal.services import closed_year_for, report_period  # noqa: E402
from reports.exports import csv_response  # noqa: E402

from .forms import CompanySponsorForm  # noqa: E402
from .models import CompanySponsor  # noqa: E402


def _sponsor_totals(rows):
    """[(product name, unit, total qty)] for the rows shown."""

    totals = {}

    for s in rows:
        key = (s.product.name, s.product.unit)
        totals[key] = totals.get(key, Decimal('0')) + s.quantity

    return [(name, unit, qty) for (name, unit), qty in sorted(totals.items())]


@company_required('SALES', 'can_view')
def company_sponsor_list(request):

    fy, date_from, date_to = report_period(request)

    sponsors = (
        CompanySponsor.objects
        .filter(sponsor_date__gte=date_from, sponsor_date__lte=date_to)
        .select_related('product', 'customer', 'created_by')
    )

    search = request.GET.get('search', '').strip()

    if search:
        sponsors = sponsors.filter(
            Q(product__name__icontains=search)
            | Q(customer__name__icontains=search)
            | Q(recipient__icontains=search)
            | Q(purpose__icontains=search)
        )

    sponsors = list(sponsors)

    if request.GET.get('export') == 'csv':
        return csv_response(
            f'company_sponsors_{date_from}_{date_to}',
            ['Date', 'Product', 'Quantity', 'Unit', 'Given to', 'Customer',
             'Purpose', 'Entered by'],
            [[s.sponsor_date, s.product.name, s.quantity, s.product.unit,
              s.recipient_name, s.customer.name if s.customer else '',
              s.purpose, s.created_by or ''] for s in sponsors],
        )

    return render(request, 'sales/company_sponsor_list.html', {
        'sponsors': sponsors,
        'totals': _sponsor_totals(sponsors),
        'period': (date_from, date_to),
        'search': search,
    })


def _save_sponsor(request, form, template, title):

    try:
        with transaction.atomic():
            sponsor = form.save(commit=False)
            if not sponsor.pk:
                sponsor.created_by = request.user
            # Stock moves in StockMovementMixin.save.
            sponsor.save()
    except InsufficientStock as e:
        form.add_error(None, str(e))
        return render(request, template, {'form': form, 'title': title})

    messages.success(
        request,
        f'Sponsor saved: {sponsor.quantity} {sponsor.product.unit} of '
        f'{sponsor.product.name} to {sponsor.recipient_name}.'
    )

    return redirect('company_sponsor_list')


@company_required('SALES', 'can_add')
def company_sponsor_create(request):

    form = CompanySponsorForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        return _save_sponsor(request, form, 'sales/company_sponsor_form.html', 'Give Sponsor')

    return render(request, 'sales/company_sponsor_form.html', {
        'form': form,
        'title': 'Give Sponsor',
    })


@company_required('SALES', 'can_edit')
def company_sponsor_edit(request, pk):

    sponsor = get_object_or_404(CompanySponsor, pk=pk)

    form = CompanySponsorForm(request.POST or None, instance=sponsor)

    if request.method == 'POST' and form.is_valid():
        return _save_sponsor(request, form, 'sales/company_sponsor_form.html', 'Edit Sponsor')

    return render(request, 'sales/company_sponsor_form.html', {
        'form': form,
        'title': 'Edit Sponsor',
        'sponsor': sponsor,
    })


@require_POST
@company_required('SALES', 'can_delete')
def company_sponsor_delete(request, pk):

    sponsor = get_object_or_404(CompanySponsor, pk=pk)

    fy = closed_year_for(sponsor.sponsor_date)

    if fy:
        messages.error(request, f'FY {fy.name} is closed; this sponsor can no longer be deleted.')
        return redirect('company_sponsor_list')

    label = str(sponsor)

    # post_delete puts the goods back in stock.
    with transaction.atomic():
        sponsor.delete()

    messages.success(request, f'Sponsor deleted and stock returned: {label}.')

    return redirect('company_sponsor_list')


@company_required('REPORT', 'can_view')
def dealer_sponsor_report(request):
    """What dealers gave away as sponsor (from the dealer portal and
    vehicle trips). Read-only for the company."""

    from dealer_portal.models import DealerSponsor
    from dealers.models import Dealer

    fy, date_from, date_to = report_period(request)

    rows = (
        DealerSponsor.objects
        .filter(sponsor_date__gte=date_from, sponsor_date__lte=date_to)
        .select_related('dealer', 'product', 'customer', 'vehicle', 'vehicle_dispatch')
        .order_by('-sponsor_date', '-id')
    )

    dealer_id = request.GET.get('dealer', '')

    if dealer_id.isdigit():
        rows = rows.filter(dealer_id=dealer_id)

    rows = list(rows)

    if request.GET.get('export') == 'csv':
        return csv_response(
            f'dealer_sponsors_{date_from}_{date_to}',
            ['Date', 'Dealer', 'Source', 'Vehicle', 'Customer', 'Product',
             'Quantity', 'Remarks'],
            [[r.sponsor_date, r.dealer.name, r.get_source_display(),
              r.vehicle.vehicle_no if r.vehicle else '',
              r.customer.name if r.customer else '', r.product.name,
              r.quantity, r.remarks] for r in rows],
        )

    return render(request, 'sales/dealer_sponsor_report.html', {
        'rows': rows,
        'totals': _sponsor_totals(rows),
        'period': (date_from, date_to),
        'dealers': Dealer.objects.order_by('name'),
        'selected_dealer': dealer_id,
    })



@require_POST
@company_required('SALES', 'can_delete')
def customer_delete(request, pk):

    from panchamul.records import delete_or_deactivate

    customer = get_object_or_404(Customer, pk=pk)

    delete_or_deactivate(request, customer, f'Customer {customer.name}')

    return redirect('customer_list')



# =====================================================
# EDIT / DELETE COMPANY SALES
# =====================================================

from .forms import SaleEditForm  # noqa: E402
from .utils import rebuild_customer_balances  # noqa: E402


def _sale_ledger_rows(sale, invoice_no=None):

    return CustomerLedger.objects.filter(
        customer=sale.customer,
        reference=invoice_no or sale.invoice_no,
        remarks__in=('Company Sale', 'Company Sale Payment'),
    )


def _sale_status(sale):

    if sale.total_amount - sale.paid_amount <= 0:
        return 'PAID'

    if sale.paid_amount > 0:
        return 'PARTIAL'

    return 'UNPAID'


@company_required('SALES', 'can_edit')
def sale_edit(request, pk):

    sale = get_object_or_404(Sale.objects.select_related('customer'), pk=pk)

    old_invoice = sale.invoice_no

    form = SaleEditForm(request.POST or None, instance=sale)

    if request.method == 'POST' and form.is_valid():

        with transaction.atomic():

            sale = form.save(commit=False)
            sale.due_amount = sale.total_amount - sale.paid_amount
            sale.status = _sale_status(sale)
            sale.save()

            rows = CustomerLedger.objects.filter(
                pk__in=list(_sale_ledger_rows(sale, old_invoice).values_list('pk', flat=True))
            )

            rows.update(reference=sale.invoice_no)

            payment = rows.filter(entry_type='PAYMENT').first()

            if sale.paid_amount > 0 and payment:
                payment.credit = sale.paid_amount
                payment.save(update_fields=['credit'])
            elif sale.paid_amount > 0:
                CustomerLedger.objects.create(
                    customer=sale.customer,
                    entry_type='PAYMENT',
                    credit=sale.paid_amount,
                    reference=sale.invoice_no,
                    remarks='Company Sale Payment',
                )
            elif payment:
                payment.delete()

            rebuild_customer_balances(sale.customer)

        messages.success(request, f'Sale {sale.invoice_no} saved.')

        return redirect('sale_list')

    return render(request, 'sales/sale_edit.html', {
        'form': form,
        'sale': sale,
        'items': sale.items.select_related('product'),
    })


@require_POST
@company_required('SALES', 'can_delete')
def sale_delete(request, pk):
    """Delete a sale: goods (including bonus) go back to stock and its
    ledger rows are removed."""

    sale = get_object_or_404(Sale.objects.select_related('customer'), pk=pk)

    fy = closed_year_for(sale.sale_date)

    if fy:
        messages.error(request, f'FY {fy.name} is closed; this sale can no longer be deleted.')
        return redirect('sale_list')

    if SalesReturn.objects.filter(sale=sale).exists():
        messages.error(
            request,
            f'Sale {sale.invoice_no} has sales returns, so it cannot be deleted.'
        )
        return redirect('sale_list')

    try:

        with transaction.atomic():

            for item in sale.items.select_related('product'):
                change_product_stock(
                    item.product,
                    item.quantity + item.bonus_quantity,
                    allow_negative=True,
                    entry={
                        'date': sale.sale_date,
                        'txn_type': 'SALE',
                        'reference': f'Reversal: Sale invoice {sale.invoice_no} '
                                     f'({sale.customer}) (deleted)',
                        'user': request.user,
                        'source': sale,
                        'is_reversal': True,
                    }
                )

            _sale_ledger_rows(sale).delete()

            invoice, customer = sale.invoice_no, sale.customer

            sale.delete()

            rebuild_customer_balances(customer)

    except InsufficientStock as e:
        messages.error(request, f'Cannot delete sale: {e}')
        return redirect('sale_list')

    messages.success(request, f'Sale {invoice} deleted; its goods are back in stock.')

    return redirect('sale_list')
