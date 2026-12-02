import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.decorators import company_required
from fiscal.services import closed_year_for, report_period
from reports.exports import csv_response
from inventory.models import Product
from inventory.stock import (
    InsufficientStock,
    change_dealer_stock,
    change_product_stock,
)

from . import ledger
from .forms import DealerForm, DealerPaymentForm
from .models import (
    Dealer,
    DealerPayment,
    DealerReturn,
    DealerReturnItem,
)


@company_required('DEALER', 'can_view')
def dealer_list(request):

    dealers = Dealer.objects.all().order_by('-id')

    return render(
        request,
        'dashboard/super_admin/dealer_list.html',
        {
            'dealers': dealers
        }
    )


@company_required('DEALER', 'can_add')
def dealer_create(request):

    form = DealerForm(
        request.POST or None
    )

    if form.is_valid():

        dealer = form.save(
            commit=False
        )

        dealer.created_by = request.user

        dealer.save()

        return redirect(
            'dealer_list'
        )

    return render(
        request,
        'dashboard/super_admin/dealer_create.html',
        {
            'form': form
        }
    )


@company_required('DEALER', 'can_edit')
def dealer_edit(request, pk):

    dealer = get_object_or_404(
        Dealer,
        pk=pk
    )

    form = DealerForm(
        request.POST or None,
        instance=dealer
    )

    if form.is_valid():

        form.save()

        return redirect(
            'dealer_list'
        )

    return render(
        request,
        'dashboard/super_admin/dealer_create.html',
        {
            'form': form
        }
    )


@require_POST
@company_required('DEALER', 'can_delete')
def dealer_delete(request, pk):

    dealer = get_object_or_404(
        Dealer,
        pk=pk
    )

    dealer.is_active = False

    dealer.save(update_fields=['is_active'])

    return redirect(
        'dealer_list'
    )


@require_POST
@company_required('DEALER', 'can_edit')
def dealer_toggle_status(request, pk):

    dealer = get_object_or_404(
        Dealer,
        pk=pk
    )

    dealer.is_active = not dealer.is_active

    dealer.save(update_fields=['is_active'])

    return redirect(
        'dealer_list'
    )


@company_required('PAYMENT', 'can_add')
def dealer_payment_create(request):

    initial = {}

    dealer_id = request.GET.get('dealer')

    if dealer_id and dealer_id.isdigit():
        initial['dealer'] = int(dealer_id)

    form = DealerPaymentForm(
        request.POST or None,
        initial=initial
    )

    if form.is_valid():

        payment = form.save(commit=False)
        payment.created_by = request.user
        payment.source = 'COMPANY'
        payment.status = 'CONFIRMED'
        payment.reviewed_by = request.user
        payment.reviewed_at = timezone.now()
        payment.save()

        messages.success(
            request,
            f'Payment of Rs. {payment.amount} from {payment.dealer} recorded.'
        )

        return redirect(
            'dealer_payment_list'
        )

    return render(
        request,
        'dashboard/dealer/dealer_payment_create.html',
        {
            'form': form
        }
    )


@company_required('PAYMENT', 'can_view')
def dealer_payment_list(request):

    fy, date_from, date_to = report_period(request)

    payments = (
        DealerPayment.objects
        .filter(payment_date__gte=date_from, payment_date__lte=date_to)
        .select_related('dealer', 'created_by', 'reviewed_by')
        .order_by('-payment_date', '-id')
    )

    status = request.GET.get('status', '')

    if status in dict(DealerPayment.STATUS_CHOICES):
        payments = payments.filter(status=status)

    dealer_id = request.GET.get('dealer', '')

    if dealer_id.isdigit():
        payments = payments.filter(dealer_id=dealer_id)

    payments = list(payments)

    # Pending payments are shown whatever the period, so none get missed.
    pending = list(
        DealerPayment.objects
        .filter(status='PENDING')
        .select_related('dealer', 'created_by')
        .order_by('payment_date', 'id')
    )

    return render(
        request,
        'dashboard/dealer/dealer_payment_list.html',
        {
            'payments': payments,
            'pending': pending,
            'dealers': Dealer.objects.order_by('name'),
            'statuses': DealerPayment.STATUS_CHOICES,
            'selected_status': status,
            'selected_dealer': dealer_id,
            'period': (date_from, date_to),
            'confirmed_total': sum(
                (p.amount for p in payments if p.status == 'CONFIRMED'),
                Decimal('0')
            ),
        }
    )


def _safe_next(request):
    target = request.POST.get('next') or ''
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return 'dealer_payment_list'


def _review_payment(request, pk, new_status):

    payment = get_object_or_404(DealerPayment, pk=pk)

    # Only a pending payment can be reviewed, and only once.
    updated = DealerPayment.objects.filter(
        pk=payment.pk, status='PENDING'
    ).update(
        status=new_status,
        reviewed_by=request.user,
        reviewed_at=timezone.now(),
        review_note=(request.POST.get('note') or '').strip()[:255],
    )

    if updated:
        verb = 'confirmed' if new_status == 'CONFIRMED' else 'rejected'
        messages.success(
            request,
            f'Payment of Rs. {payment.amount} from {payment.dealer} {verb}.'
        )
    else:
        messages.warning(request, 'This payment was already reviewed.')

    return redirect(_safe_next(request))


@require_POST
@company_required('PAYMENT', 'can_edit')
def dealer_payment_confirm(request, pk):
    return _review_payment(request, pk, 'CONFIRMED')


@require_POST
@company_required('PAYMENT', 'can_edit')
def dealer_payment_reject(request, pk):
    return _review_payment(request, pk, 'REJECTED')


@require_POST
@company_required('PAYMENT', 'can_delete')
def dealer_payment_delete(request, pk):

    payment = get_object_or_404(DealerPayment, pk=pk)

    fy = closed_year_for(payment.payment_date)

    if fy:
        messages.error(
            request,
            f'This payment is in closed FY {fy.name} and cannot be deleted.'
        )
    else:
        payment.delete()
        messages.success(request, 'Dealer payment deleted.')

    return redirect(_safe_next(request))


@company_required('PAYMENT', 'can_view')
def dealer_ledger(request, dealer_id):

    dealer = get_object_or_404(
        Dealer,
        id=dealer_id
    )

    fy, date_from, date_to = report_period(request)

    opening, rows, totals = ledger.dealer_ledger(dealer, date_from, date_to)

    pending = list(
        DealerPayment.objects.filter(dealer=dealer, status='PENDING')
        .order_by('payment_date', 'id')
    )

    if request.GET.get('export') == 'csv':
        return csv_response(
            f'dealer_ledger_{dealer.name}_{date_from}_{date_to}',
            ['Date', 'Type', 'Reference', 'Description',
             'Debit (owes)', 'Credit (paid/returned)', 'Balance'],
            [[date_from, 'OPENING', '', 'Opening balance', '', '', opening]]
            + [[r['date'], r['type_label'], r['reference'], r['description'],
                r['debit'] or '', r['credit'] or '', r['balance']]
               for r in rows]
            + [['', '', '', 'Total', totals['debit'], totals['credit'],
                totals['closing']]],
        )

    return render(
        request,
        'dashboard/dealer/dealer_ledger.html',
        {
            'dealer': dealer,
            'opening': opening,
            'rows': rows,
            'totals': totals,
            'pending': pending,
            'period': (date_from, date_to),
        }
    )


@company_required('PAYMENT', 'can_view')
def dealer_outstanding_report(request):

    fy, date_from, date_to = report_period(request)

    dealers = ledger.dealer_balances(date_to=date_to)

    totals = {
        key: sum((getattr(d, key) for d in dealers), Decimal('0'))
        for key in ('opening_balance', 'dispatched', 'returned', 'paid',
                    'pending', 'balance')
    }

    if request.GET.get('export') == 'csv':
        return csv_response(
            f'dealer_outstanding_{date_to}',
            ['Dealer', 'Phone', 'Opening', 'Dispatched', 'Returned',
             'Paid (confirmed)', 'Balance', 'Pending payments'],
            [[d.name, d.phone, d.opening_balance, d.dispatched, d.returned,
              d.paid, d.balance, d.pending] for d in dealers]
            + [['Total', '', totals['opening_balance'], totals['dispatched'],
                totals['returned'], totals['paid'], totals['balance'],
                totals['pending']]],
        )

    return render(
        request,
        'dashboard/dealer/dealer_outstanding_report.html',
        {
            'dealers': dealers,
            'totals': totals,
            'period': (date_from, date_to),
        }
    )


@company_required('DISPATCH', 'can_add')
def dealer_return_create(request):

    dealers = Dealer.objects.all()
    products = Product.objects.filter(is_active=True)

    def error(message):
        return render(
            request,
            'dashboard/dealer/dealer_return_create.html',
            {
                'dealers': dealers,
                'products': products,
                'error': message
            }
        )

    if request.method == 'POST':

        dealer = get_object_or_404(
            Dealer,
            id=request.POST.get('dealer')
        )

        try:
            items = json.loads(request.POST.get('items_json') or '[]')
        except json.JSONDecodeError:
            return error('Invalid item data.')

        if not items:
            return error('Add at least one item.')

        try:

            with transaction.atomic():

                dealer_return = DealerReturn.objects.create(
                    dealer=dealer,
                    return_no=request.POST.get('return_no'),
                    return_date=request.POST.get('return_date'),
                    remarks=request.POST.get('remarks'),
                    created_by=request.user
                )

                total_amount = Decimal('0')

                for item in items:

                    product = Product.objects.filter(
                        id=item.get('product')
                    ).first()

                    if product is None:
                        raise ValueError('Invalid product selected.')

                    try:
                        qty = Decimal(str(item['quantity']))
                        rate = Decimal(str(item['rate']))
                    except (KeyError, InvalidOperation):
                        raise ValueError(
                            f'Invalid quantity or rate for {product.name}.'
                        )

                    if qty <= 0 or rate < 0:
                        raise ValueError(
                            f'Invalid quantity or rate for {product.name}.'
                        )

                    amount = qty * rate

                    total_amount += amount

                    DealerReturnItem.objects.create(
                        dealer_return=dealer_return,
                        product=product,
                        quantity=qty,
                        rate=rate,
                        amount=amount
                    )

                    # Stock moves from the dealer back to the company.
                    change_dealer_stock(dealer, product, -qty)
                    change_product_stock(
                        product,
                        qty,
                        entry={
                            'date': dealer_return.return_date,
                            'txn_type': 'DEALER_RETURN',
                            'reference': f'Dealer return {dealer_return.return_no} ({dealer.name})',
                            'user': request.user,
                            'source': dealer_return,
                        }
                    )

                dealer_return.total_amount = total_amount

                dealer_return.save(update_fields=['total_amount'])

        except (ValueError, InsufficientStock) as e:
            return error(str(e))

        return redirect('company_dealer_stock_list')

    return render(
        request,
        'dashboard/dealer/dealer_return_create.html',
        {
            'dealers': dealers,
            'products': products
        }
    )
