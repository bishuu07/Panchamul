import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.decorators import company_required
from fiscal.services import report_period
from reports.exports import csv_response

from .forms import (
    DispatchForm,
    MaterialIssueForm,
    MaterialReturnForm,
    ProductForm,
    ProductionForm,
    RawMaterialForm,
    RawMaterialPurchaseForm,
    StockAdjustmentForm,
    SupplierForm,
)
from .models import (
    DealerStock,
    Dispatch,
    DispatchItem,
    MaterialIssue,
    MaterialIssueItem,
    MaterialReturn,
    MaterialReturnItem,
    Product,
    Production,
    ProductionItem,
    RawMaterial,
    RawMaterialPurchase,
    RawMaterialPurchaseItem,
    StockAdjustment,
    Supplier,
    SupplierPayment,
)
from .forms import PurchaseEditForm, StockAdjustmentEditForm, SupplierPaymentForm
from .ledger import item_ledger, reconciliation
from .payables import purchases_with_totals, supplier_balances, supplier_ledger
from .stock import InsufficientStock, change_material_stock, change_product_stock


def _load_items(request):

    try:
        items = json.loads(request.POST.get('items_json') or '[]')
    except json.JSONDecodeError:
        return None

    return items if isinstance(items, list) else None


# =====================================================
# RAW MATERIALS
# =====================================================

@company_required('PRODUCT', 'can_view')
def raw_material_list(request):

    materials = RawMaterial.objects.all().order_by('-id')

    return render(
        request,
        'inventory/raw_material_list.html',
        {
            'materials': materials
        }
    )


@company_required('PRODUCT', 'can_add')
def raw_material_create(request):

    form = RawMaterialForm(
        request.POST or None
    )

    if form.is_valid():

        form.save()

        return redirect(
            'raw_material_list'
        )

    return render(
        request,
        'inventory/raw_material_create.html',
        {
            'form': form
        }
    )


@company_required('PRODUCT', 'can_edit')
def raw_material_edit(request, pk):

    material = get_object_or_404(
        RawMaterial,
        pk=pk
    )

    form = RawMaterialForm(
        request.POST or None,
        instance=material
    )

    if form.is_valid():

        form.save()

        return redirect(
            'raw_material_list'
        )

    return render(
        request,
        'inventory/raw_material_create.html',
        {
            'form': form
        }
    )


@require_POST
@company_required('PRODUCT', 'can_delete')
def raw_material_delete(request, pk):

    material = get_object_or_404(
        RawMaterial,
        pk=pk
    )

    has_history = (
        RawMaterialPurchaseItem.objects.filter(raw_material=material).exists()
        or MaterialIssueItem.objects.filter(raw_material=material).exists()
        or MaterialReturnItem.objects.filter(raw_material=material).exists()
    )

    # A material with transactions is only deactivated, so its
    # purchase / issue / return history and stock stay intact.
    if has_history:
        material.is_active = False
        material.save(update_fields=['is_active'])
    else:
        material.delete()

    return redirect(
        'raw_material_list'
    )


# =====================================================
# SUPPLIERS
# =====================================================

@company_required('PURCHASE', 'can_view')
def supplier_list(request):

    suppliers = Supplier.objects.all().order_by('-id')

    return render(
        request,
        'inventory/supplier_list.html',
        {
            'suppliers': suppliers
        }
    )


@company_required('PURCHASE', 'can_add')
def supplier_create(request):

    form = SupplierForm(
        request.POST or None
    )

    if form.is_valid():

        form.save()

        return redirect(
            'supplier_list'
        )

    return render(
        request,
        'inventory/supplier_create.html',
        {
            'form': form
        }
    )


@company_required('PURCHASE', 'can_edit')
def supplier_edit(request, pk):

    supplier = get_object_or_404(
        Supplier,
        pk=pk
    )

    form = SupplierForm(
        request.POST or None,
        instance=supplier
    )

    if form.is_valid():

        form.save()

        return redirect(
            'supplier_list'
        )

    return render(
        request,
        'inventory/supplier_create.html',
        {
            'form': form
        }
    )


@require_POST
@company_required('PURCHASE', 'can_delete')
def supplier_delete(request, pk):

    supplier = get_object_or_404(
        Supplier,
        pk=pk
    )

    # Deleting a supplier would cascade-delete its purchases (and the
    # stock they added) and lose its payment history, so suppliers with
    # purchases or payments are deactivated instead.
    if (
        RawMaterialPurchase.objects.filter(supplier=supplier).exists()
        or SupplierPayment.objects.filter(supplier=supplier).exists()
    ):
        supplier.is_active = False
        supplier.save(update_fields=['is_active'])
    else:
        supplier.delete()

    return redirect(
        'supplier_list'
    )


# =====================================================
# PURCHASES
# =====================================================

@company_required('PURCHASE', 'can_add')
def purchase_create(request):

    form = RawMaterialPurchaseForm(
        request.POST or None
    )

    materials = RawMaterial.objects.filter(
        is_active=True
    )

    if request.method == 'POST' and form.is_valid():

        items = _load_items(request)

        if items is None:

            return render(
                request,
                'inventory/purchase_create.html',
                {
                    'form': form,
                    'materials': materials,
                    'error': 'Invalid material data.'
                }
            )

        # Validate every row before writing anything.
        error = None
        valid_items = []

        try:
            valid_items = _parse_purchase_items(
                items, form.cleaned_data.get('manage_stock', True)
            )
        except _PurchaseProblem as e:
            error = str(e)

        total = sum((q * r for _, _, q, r in valid_items), Decimal('0'))

        paid_amount = form.cleaned_data.get('paid_amount') or Decimal('0')

        if not error and paid_amount > total:
            error = (
                f'Paid now (Rs. {paid_amount}) cannot be more than the '
                f'purchase total (Rs. {total}). Record any advance as a '
                f'separate supplier payment.'
            )

        if error:
            return render(
                request,
                'inventory/purchase_create.html',
                {
                    'form': form,
                    'materials': materials,
                    'error': error,
                    # Keep what was typed so the rows are not lost.
                    'initial_items': items,
                }
            )

        with transaction.atomic():

            purchase = form.save(
                commit=False
            )

            purchase.created_by = request.user

            purchase.save()

            for material, description, qty, rate in valid_items:

                # Adds to raw material stock (see StockMovementMixin);
                # non-stock rows have no material and move nothing.
                RawMaterialPurchaseItem.objects.create(
                    purchase=purchase,
                    raw_material=material,
                    description=description,
                    quantity=qty,
                    rate=rate,
                    amount=qty * rate
                )

            if paid_amount > 0:
                SupplierPayment.objects.create(
                    supplier=purchase.supplier,
                    purchase=purchase,
                    payment_date=purchase.purchase_date,
                    amount=paid_amount,
                    payment_method=(
                        form.cleaned_data.get('payment_method') or 'CASH'
                    ),
                    remarks='Paid at time of purchase',
                    created_by=request.user,
                )

        messages.success(
            request,
            f'Purchase {purchase.invoice_number} saved. '
            f'Due to {purchase.supplier}: Rs. {total - paid_amount}.'
        )

        return redirect(
            'purchase_detail',
            purchase.pk
        )

    return render(
        request,
        'inventory/purchase_create.html',
        {
            'form': form,
            'materials': materials
        }
    )


@company_required('PURCHASE', 'can_view')
def purchase_list(request):

    fy, date_from, date_to = report_period(request)

    purchases = list(
        purchases_with_totals(
            RawMaterialPurchase.objects
            .filter(purchase_date__gte=date_from, purchase_date__lte=date_to)
            .select_related('supplier', 'created_by')
        )
        .annotate(item_count=Count('items'))
        .order_by('-purchase_date', '-id')
    )

    return render(
        request,
        'inventory/purchase_list.html',
        {
            'purchases': purchases,
            'period': (date_from, date_to),
            'grand_total': sum((p.total for p in purchases), Decimal('0')),
            'grand_paid': sum((p.paid for p in purchases), Decimal('0')),
            'grand_due': sum((p.due for p in purchases), Decimal('0')),
        }
    )


class _PurchaseProblem(Exception):
    pass


def _parse_purchase_items(items, manage_stock=True):
    """[(material, description, qty, rate)] from the item rows; skips
    empty rows.

    Stock bills need a raw material on every row (description is empty).
    Non-stock bills (e.g. food) need a description instead and have no
    material, so they never move stock.
    """

    rows = []

    for item in items:

        qty_text = str(item.get('quantity', '')).strip()
        rate_text = str(item.get('rate', '')).strip()

        if qty_text == '' and rate_text == '':
            continue

        if manage_stock:
            material = RawMaterial.objects.filter(id=item.get('material')).first()
            if material is None:
                raise _PurchaseProblem('Invalid material selected.')
            description = ''
            label = material.name
        else:
            material = None
            description = str(item.get('description', '')).strip()[:200]
            if not description:
                raise _PurchaseProblem(
                    'Enter a description for every item on a non-stock bill.'
                )
            label = description

        try:
            qty = Decimal(qty_text)
            rate = Decimal(rate_text)
        except InvalidOperation:
            raise _PurchaseProblem(f'Invalid quantity or rate for {label}.')

        if qty <= 0 or rate < 0:
            raise _PurchaseProblem(f'Invalid quantity or rate for {label}.')

        rows.append((material, description, qty, rate))

    if not rows:
        raise _PurchaseProblem('Add at least one item with a quantity and rate.')

    return rows


def _check_materials_not_negative(material_ids):

    short = RawMaterial.objects.filter(pk__in=material_ids, current_stock__lt=0)

    if short.exists():
        names = ', '.join(f'{m.name} ({m.current_stock})' for m in short)
        raise _PurchaseProblem(
            f'This would make stock negative: {names}. Those materials have '
            f'already been issued to production since this purchase.'
        )


@company_required('PURCHASE', 'can_edit')
def purchase_edit(request, pk):
    """Edit header and items. Old items are reversed out of stock and the
    new ones added, so the ledger shows exactly what changed."""

    purchase = get_object_or_404(
        RawMaterialPurchase.objects.select_related('supplier'), pk=pk
    )

    form = PurchaseEditForm(request.POST or None, instance=purchase)

    materials = RawMaterial.objects.filter(is_active=True)

    current_items = [
        {
            'material': i.raw_material_id,
            'description': i.description,
            'quantity': str(i.quantity),
            'rate': str(i.rate),
        }
        for i in purchase.items.all()
    ]

    def page(error=None, items=None):
        return render(request, 'inventory/purchase_create.html', {
            'form': form,
            'materials': materials | RawMaterial.objects.filter(
                pk__in=[i['material'] for i in current_items if i['material']]
            ),
            'error': error,
            'initial_items': items if items is not None else current_items,
            'purchase': purchase,
        })

    if request.method == 'POST' and form.is_valid():

        items = _load_items(request)

        if items is None:
            return page('Invalid material data.')

        try:

            rows = _parse_purchase_items(
                items, form.cleaned_data.get('manage_stock', True)
            )

            total = sum((q * r for _, _, q, r in rows), Decimal('0'))

            paid = purchase.payments.aggregate(t=Sum('amount'))['t'] or Decimal('0')

            if total < paid:
                raise _PurchaseProblem(
                    f'The new total (Rs. {total}) is less than what was already '
                    f'paid against this invoice (Rs. {paid}). Delete or move '
                    f'those payments first.'
                )

            if form.cleaned_data['supplier'].pk != purchase.supplier_id and paid:
                raise _PurchaseProblem(
                    'This invoice has payments to the current supplier. Delete '
                    'those payments before changing the supplier.'
                )

            with transaction.atomic():

                # Load the items with the purchase as stored, so their
                # reversal rows keep the original date and invoice.
                old_items = list(
                    RawMaterialPurchaseItem.objects
                    .filter(purchase_id=purchase.pk)
                    .select_related('purchase', 'purchase__supplier')
                )

                touched = {i.raw_material_id for i in old_items if i.raw_material_id}

                # Deleting reverses stock (post_delete signal).
                for old in old_items:
                    old.delete()

                form.save()

                for material, description, qty, rate in rows:
                    if material is not None:
                        touched.add(material.pk)
                    RawMaterialPurchaseItem.objects.create(
                        purchase=purchase,
                        raw_material=material,
                        description=description,
                        quantity=qty,
                        rate=rate,
                        amount=qty * rate,
                    )

                _check_materials_not_negative(touched)

        except (_PurchaseProblem, InsufficientStock) as e:
            return page(str(e), items)

        messages.success(request, f'Purchase {purchase.invoice_number} saved.')

        return redirect('purchase_detail', purchase.pk)

    return page()


@require_POST
@company_required('PURCHASE', 'can_delete')
def purchase_delete(request, pk):

    purchase = get_object_or_404(RawMaterialPurchase, pk=pk)

    from fiscal.services import closed_year_for

    fy = closed_year_for(purchase.purchase_date)

    if fy:
        messages.error(request, f'FY {fy.name} is closed; this purchase can no longer be deleted.')
        return redirect('purchase_detail', pk)

    count = purchase.payments.count()

    if count:
        messages.error(
            request,
            f'Purchase {purchase.invoice_number} has {count} payment(s). '
            f'Delete those supplier payments first.'
        )
        return redirect('purchase_detail', pk)

    try:
        with transaction.atomic():
            touched = set(
                purchase.items
                .filter(raw_material__isnull=False)
                .values_list('raw_material_id', flat=True)
            )
            invoice = purchase.invoice_number
            # Each item reverses its own stock when deleted.
            for item in (
                RawMaterialPurchaseItem.objects
                .filter(purchase_id=purchase.pk)
                .select_related('purchase', 'purchase__supplier')
            ):
                item.delete()
            purchase.delete()
            _check_materials_not_negative(touched)
    except (_PurchaseProblem, InsufficientStock) as e:
        messages.error(request, f'Cannot delete purchase: {e}')
        return redirect('purchase_detail', pk)

    messages.success(request, f'Purchase {invoice} deleted and its stock removed.')

    return redirect('purchase_list')


# =====================================================
# MATERIAL ISSUES
# =====================================================

@company_required('PRODUCTION', 'can_add')
def issue_create(request):

    form = MaterialIssueForm(
        request.POST or None
    )

    materials = RawMaterial.objects.filter(
        is_active=True
    )

    def error(message):
        return render(
            request,
            'inventory/issue_create.html',
            {
                'form': form,
                'materials': materials,
                'error': message
            }
        )

    if request.method == 'POST' and form.is_valid():

        items = _load_items(request)

        if items is None:
            return error('Invalid material data.')

        if not items:
            return error('Please add at least one material.')

        try:

            with transaction.atomic():

                issue = form.save(
                    commit=False
                )

                issue.issued_by = request.user

                issue.save()

                for item in items:

                    material_id = item.get('material')

                    if not material_id:
                        raise ValueError('Invalid material selected.')

                    try:
                        qty = Decimal(str(item.get('quantity')))
                    except (InvalidOperation, TypeError):
                        raise ValueError('Invalid quantity.')

                    if qty <= 0:
                        raise ValueError(
                            'Quantity must be greater than zero.'
                        )

                    material = RawMaterial.objects.filter(
                        id=material_id,
                        is_active=True
                    ).first()

                    if material is None:
                        raise ValueError('Invalid material selected.')

                    # Deducts stock; raises InsufficientStock if there
                    # isn't enough (see StockMovementMixin).
                    MaterialIssueItem.objects.create(
                        issue=issue,
                        raw_material=material,
                        quantity=qty
                    )

        except (ValueError, InsufficientStock) as e:
            return error(str(e))

        return redirect(
            'issue_list'
        )

    return render(
        request,
        'inventory/issue_create.html',
        {
            'form': form,
            'materials': materials
        }
    )


@company_required('PRODUCTION', 'can_view')
def issue_list(request):

    fy, date_from, date_to = report_period(request)

    issues = MaterialIssue.objects.filter(
        issue_date__gte=date_from,
        issue_date__lte=date_to
    ).prefetch_related(
        'items',
        'items__raw_material'
    ).order_by('-issue_date', '-id')

    return render(
        request,
        'inventory/issue_list.html',
        {
            'issues': issues
        }
    )


# =====================================================
# MATERIAL RETURNS
# =====================================================

@company_required('PRODUCTION', 'can_view')
def return_list(request):

    fy, date_from, date_to = report_period(request)

    returns = MaterialReturn.objects.filter(
        return_date__gte=date_from,
        return_date__lte=date_to
    ).prefetch_related('items', 'items__raw_material').order_by('-return_date', '-id')

    return render(
        request,
        'inventory/return_list.html',
        {
            'returns': returns,
        }
    )


@company_required('PRODUCTION', 'can_add')
def return_create(request):

    form = MaterialReturnForm(
        request.POST or None
    )

    materials = RawMaterial.objects.filter(
        is_active=True
    )

    if request.method == 'POST' and form.is_valid():

        items = _load_items(request)

        if items is None:

            return render(
                request,
                'inventory/return_create.html',
                {
                    'form': form,
                    'materials': materials,
                    'error': 'Invalid material data.'
                }
            )

        with transaction.atomic():

            material_return = form.save(
                commit=False
            )

            material_return.created_by = request.user

            material_return.save()

            for item in items:

                try:
                    qty = Decimal(str(item.get('quantity') or '0'))
                except InvalidOperation:
                    continue

                if qty <= 0:
                    continue

                material = get_object_or_404(
                    RawMaterial,
                    id=item.get('material')
                )

                # Adds back to stock (see StockMovementMixin).
                MaterialReturnItem.objects.create(
                    material_return=material_return,
                    raw_material=material,
                    quantity=qty
                )

        return redirect(
            'return_list'
        )

    return render(
        request,
        'inventory/return_create.html',
        {
            'form': form,
            'materials': materials,
        }
    )


# =====================================================
# PRODUCTS & PRODUCTION
# =====================================================

@company_required('PRODUCTION', 'can_view')
def production_list(request):

    fy, date_from, date_to = report_period(request)

    productions = Production.objects.filter(
        production_date__gte=date_from,
        production_date__lte=date_to
    ).prefetch_related('items', 'items__product').order_by('-production_date', '-id')

    return render(
        request,
        'inventory/production_list.html',
        {
            'productions': productions
        }
    )


@company_required('PRODUCT', 'can_add')
def product_create(request):

    form = ProductForm(
        request.POST or None
    )

    if form.is_valid():

        form.save()

        return redirect(
            'product_list'
        )

    return render(
        request,
        'inventory/product_create.html',
        {
            'form': form
        }
    )


@company_required('PRODUCT', 'can_view')
def product_list(request):

    products = Product.objects.all().order_by(
        '-id'
    )

    return render(
        request,
        'inventory/product_list.html',
        {
            'products': products
        }
    )


@company_required('PRODUCTION', 'can_add')
def production_create(request):

    form = ProductionForm(
        request.POST or None
    )

    products = Product.objects.filter(
        is_active=True
    )

    if request.method == 'POST' and form.is_valid():

        items = _load_items(request)

        if items is None:

            return render(
                request,
                'inventory/production_create.html',
                {
                    'form': form,
                    'products': products,
                    'error': 'Invalid product data.'
                }
            )

        with transaction.atomic():

            production = form.save(
                commit=False
            )

            production.created_by = request.user

            production.save()

            for item in items:

                product = get_object_or_404(
                    Product,
                    id=item.get('product')
                )

                try:
                    qty_produced = Decimal(
                        str(item.get('quantity_produced') or '0')
                    )
                    qty_wasted = Decimal(
                        str(item.get('quantity_wasted') or '0')
                    )
                except InvalidOperation:
                    continue

                if qty_produced < 0 or qty_wasted < 0:
                    continue

                # Adds to finished stock (see StockMovementMixin).
                ProductionItem.objects.create(
                    production=production,
                    product=product,
                    quantity_produced=qty_produced,
                    quantity_wasted=qty_wasted
                )

        return redirect(
            'production_list'
        )

    return render(
        request,
        'inventory/production_create.html',
        {
            'form': form,
            'products': products
        }
    )


@company_required('STOCK', 'can_view')
def finished_stock_list(request):

    products = Product.objects.all().order_by(
        'name'
    )

    return render(
        request,
        'inventory/finished_stock_list.html',
        {
            'products': products
        }
    )


# =====================================================
# DISPATCH TO DEALERS
# =====================================================

@company_required('DISPATCH', 'can_view')
def dealer_stock_list(request):

    stocks = DealerStock.objects.select_related(
        'dealer',
        'product'
    ).order_by(
        'dealer__name',
        'product__name'
    )

    return render(
        request,
        'inventory/dealer_stock_list.html',
        {
            'stocks': stocks
        }
    )


class _DispatchProblem(Exception):
    pass


def _parse_dispatch_items(items):
    """[(product, qty, rate)]; the amount is always qty x rate."""

    rows = []

    for item in items or []:

        product = Product.objects.filter(id=item.get('product')).first()

        if product is None:
            raise _DispatchProblem('Invalid product selected.')

        try:
            qty = Decimal(str(item.get('quantity', '')).strip())
            rate = Decimal(str(item.get('rate', '')).strip())
        except InvalidOperation:
            raise _DispatchProblem(f'Invalid quantity or rate for {product.name}.')

        if qty <= 0 or rate < 0:
            raise _DispatchProblem(f'Invalid quantity or rate for {product.name}.')

        rows.append((product, qty, rate))

    if not rows:
        raise _DispatchProblem('Please add at least one product.')

    return rows


def _dispatch_entry(dispatch, user, reversal=False, note=''):

    reference = f'Dispatch {dispatch.dispatch_no} ({dispatch.dealer.name})'

    if reversal:
        reference = f'Reversal: {reference}{note}'

    return {
        'date': dispatch.dispatch_date,
        'txn_type': 'DISPATCH',
        'reference': reference,
        'user': user,
        'source': dispatch,
        'is_reversal': reversal,
    }


def _add_dispatch_items(dispatch, rows, user):
    """Create the items and take them out of company stock."""

    total = Decimal('0')

    for product, qty, rate in rows:

        DispatchItem.objects.create(
            dispatch=dispatch,
            product=product,
            dispatched_qty=qty,
            rate=rate,
            amount=qty * rate,
        )

        # Raises InsufficientStock if not enough.
        change_product_stock(product, -qty, entry=_dispatch_entry(dispatch, user))

        total += qty * rate

    dispatch.total_amount = total
    dispatch.save(update_fields=['total_amount'])


def _remove_dispatch_items(dispatch, user, note):
    """Put a pending dispatch's goods back into company stock and delete
    its items. ``dispatch`` must still carry its stored date/dealer."""

    for item in dispatch.items.select_related('product'):
        change_product_stock(
            item.product,
            item.dispatched_qty,
            allow_negative=True,
            entry=_dispatch_entry(dispatch, user, reversal=True, note=note),
        )

    dispatch.items.all().delete()


def _dispatch_form_page(request, form, products, error=None, items=None, dispatch=None):

    return render(request, 'inventory/dispatch_create.html', {
        'form': form,
        'products': products,
        'error': error,
        'initial_items': items or [],
        'dispatch': dispatch,
    })


@company_required('DISPATCH', 'can_add')
def dispatch_create(request):

    form = DispatchForm(
        request.POST or None
    )

    products = Product.objects.filter(
        is_active=True
    )

    if request.method == 'POST' and form.is_valid():

        items = _load_items(request)

        try:

            rows = _parse_dispatch_items(items)

            with transaction.atomic():

                dispatch = form.save(commit=False)
                dispatch.created_by = request.user
                dispatch.save()

                _add_dispatch_items(dispatch, rows, request.user)

        except (_DispatchProblem, InsufficientStock) as e:
            return _dispatch_form_page(request, form, products, str(e), items)

        messages.success(request, f'Dispatch {dispatch.dispatch_no} saved. Waiting for the dealer to receive it.')

        return redirect(
            'dispatch_list'
        )

    return _dispatch_form_page(request, form, products)


def _pending_dispatch_or_error(request, pk):

    dispatch = get_object_or_404(Dispatch.objects.select_related('dealer'), pk=pk)

    if dispatch.status != 'PENDING':
        messages.error(
            request,
            f'Dispatch {dispatch.dispatch_no} has already been received by the '
            f'dealer, so it can no longer be changed. Use a dealer return or '
            f'ask the dealer to correct the receipt.'
        )
        return dispatch, False

    return dispatch, True


@company_required('DISPATCH', 'can_edit')
def dispatch_edit(request, pk):
    """Change a dispatch the dealer has not received yet. The old goods go
    back into stock and the new list is taken out again."""

    dispatch, ok = _pending_dispatch_or_error(request, pk)

    if not ok:
        return redirect('dispatch_detail', pk)

    form = DispatchForm(request.POST or None, instance=dispatch)

    current = [
        {'product': i.product_id, 'product_name': i.product.name,
         'quantity': str(i.dispatched_qty), 'rate': str(i.rate)}
        for i in dispatch.items.select_related('product')
    ]

    products = Product.objects.filter(is_active=True) | Product.objects.filter(
        pk__in=[i['product'] for i in current]
    )

    if request.method == 'POST' and form.is_valid():

        items = _load_items(request)

        try:

            rows = _parse_dispatch_items(items)

            with transaction.atomic():

                # Lock and re-check: the dealer may be approving right now.
                stored = (
                    Dispatch.objects.select_for_update()
                    .select_related('dealer')
                    .get(pk=pk)
                )

                if stored.status != 'PENDING':
                    raise _DispatchProblem(
                        'The dealer has just received this dispatch; it can no longer be changed.'
                    )

                _remove_dispatch_items(stored, request.user, ' (edited)')

                dispatch = form.save()

                _add_dispatch_items(dispatch, rows, request.user)

        except (_DispatchProblem, InsufficientStock) as e:
            return _dispatch_form_page(request, form, products, str(e), items, dispatch)

        messages.success(request, f'Dispatch {dispatch.dispatch_no} saved.')

        return redirect('dispatch_detail', dispatch.pk)

    return _dispatch_form_page(request, form, products, items=current, dispatch=dispatch)


@require_POST
@company_required('DISPATCH', 'can_delete')
def dispatch_delete(request, pk):

    dispatch, ok = _pending_dispatch_or_error(request, pk)

    if not ok:
        return redirect('dispatch_detail', pk)

    try:

        with transaction.atomic():

            stored = (
                Dispatch.objects.select_for_update()
                .select_related('dealer')
                .get(pk=pk)
            )

            if stored.status != 'PENDING':
                raise _DispatchProblem(
                    'The dealer has just received this dispatch; it can no longer be deleted.'
                )

            _remove_dispatch_items(stored, request.user, ' (deleted)')

            number = stored.dispatch_no
            stored.delete()

    except (_DispatchProblem, InsufficientStock) as e:
        messages.error(request, f'Cannot delete dispatch: {e}')
        return redirect('dispatch_detail', pk)

    messages.success(request, f'Dispatch {number} deleted; its goods are back in stock.')

    return redirect('dispatch_list')


@company_required('DISPATCH', 'can_view')
def dispatch_list(request):

    fy, date_from, date_to = report_period(request)

    dispatches = Dispatch.objects.filter(
        dispatch_date__gte=date_from,
        dispatch_date__lte=date_to
    ).select_related(
        'dealer'
    ).order_by(
        '-dispatch_date', '-id'
    )

    return render(
        request,
        'inventory/dispatch_list.html',
        {
            'dispatches': dispatches
        }
    )


# =====================================================
# PRODUCT MAINTENANCE
# =====================================================

@company_required('PRODUCT', 'can_edit')
def product_edit(request, pk):

    product = get_object_or_404(Product, pk=pk)

    form = ProductForm(request.POST or None, instance=product)

    if form.is_valid():
        form.save()
        messages.success(request, f'{product.name} updated.')
        return redirect('product_list')

    return render(
        request,
        'inventory/product_create.html',
        {'form': form, 'product': product}
    )


@require_POST
@company_required('PRODUCT', 'can_delete')
def product_delete(request, pk):

    product = get_object_or_404(Product, pk=pk)

    # Products with any stock history are only deactivated so reports,
    # invoices and the ledger keep working.
    if product.ledger_entries.exists() or product.current_stock:
        product.is_active = False
        product.save(update_fields=['is_active'])
        messages.info(request, f'{product.name} has history, so it was deactivated.')
    else:
        product.delete()
        messages.success(request, 'Product deleted.')

    return redirect('product_list')


# =====================================================
# DOCUMENT DETAILS
# =====================================================

@company_required('PURCHASE', 'can_view')
def purchase_detail(request, pk):

    purchase = get_object_or_404(
        RawMaterialPurchase.objects.select_related('supplier', 'created_by'),
        pk=pk
    )

    items = list(purchase.items.select_related('raw_material'))
    payments = list(purchase.payments.select_related('created_by'))

    total = sum((i.amount for i in items), Decimal('0'))
    paid = sum((p.amount for p in payments), Decimal('0'))

    return render(request, 'inventory/purchase_detail.html', {
        'purchase': purchase,
        'items': items,
        'total': total,
        'payments': payments,
        'paid': paid,
        'due': total - paid,
    })


@company_required('PRODUCTION', 'can_view')
def production_detail(request, pk):

    production = get_object_or_404(
        Production.objects.select_related('created_by'),
        pk=pk
    )

    # Materials issued / returned on the batch date, as a guide to what
    # the batch consumed.
    day = production.production_date

    issued = (
        MaterialIssueItem.objects
        .filter(issue__issue_date=day)
        .values('raw_material__name', 'raw_material__unit')
        .annotate(qty=Sum('quantity'))
        .order_by('raw_material__name')
    )

    returned = (
        MaterialReturnItem.objects
        .filter(material_return__return_date=day)
        .values('raw_material__name', 'raw_material__unit')
        .annotate(qty=Sum('quantity'))
        .order_by('raw_material__name')
    )

    return render(request, 'inventory/production_detail.html', {
        'production': production,
        'items': production.items.select_related('product'),
        'issued': issued,
        'returned': returned,
    })


@company_required('DISPATCH', 'can_view')
def dispatch_detail(request, pk):

    dispatch = get_object_or_404(
        Dispatch.objects.select_related('dealer', 'created_by', 'dealer_approved_by'),
        pk=pk
    )

    items = list(dispatch.items.select_related('product'))

    for i in items:
        i.charge = i.received_qty * i.rate
        i.loss_value = (i.damaged_qty + i.leakage_qty) * i.rate

    return render(request, 'inventory/dispatch_detail.html', {
        'dispatch': dispatch,
        'items': items,
        'loss_value': sum((i.loss_value for i in items), Decimal('0')),
        'returned_value': sum(
            (i.returned_qty * i.rate for i in items), Decimal('0')
        ),
    })


# =====================================================
# STOCK LEDGER & ADJUSTMENTS
# =====================================================

def _find_item(value):
    """'MATERIAL:3' / 'PRODUCT:5' -> (kind, object) or (None, None)."""

    kind, _, pk = (value or '').partition(':')

    model = {'MATERIAL': RawMaterial, 'PRODUCT': Product}.get(kind)

    if model is None or not pk.isdigit():
        return None, None

    return kind, model.objects.filter(pk=pk).first()


@company_required('STOCK', 'can_view')
def stock_ledger(request):

    fy, date_from, date_to = report_period(request)

    selected = request.GET.get('item', '')

    context = {
        'period': (date_from, date_to),
        'selected': selected,
        'materials': RawMaterial.objects.order_by('-is_active', 'name'),
        'products': Product.objects.order_by('-is_active', 'name'),
    }

    kind, item = _find_item(selected)

    if item:

        context['item'] = item
        context['kind'] = kind
        context.update(item_ledger(kind, item, date_from, date_to))

        if request.GET.get('export') == 'csv':

            rows = [['', 'Opening balance', '', '', '', context['opening']]]

            for r in context['rows']:
                rows.append([
                    r.date, r.get_txn_type_display(), r.reference,
                    r.qty_in, r.qty_out, r.running_balance,
                ])

            rows.append([
                '', 'Closing balance', '',
                context['total_in'], context['total_out'], context['closing'],
            ])

            return csv_response(
                f'stock_ledger_{item.name}_{date_from}_{date_to}',
                ['Date', 'Type', 'Reference', 'In', 'Out', 'Balance'],
                rows,
            )

    return render(request, 'inventory/stock_ledger.html', context)


@company_required('STOCK', 'can_view')
def adjustment_list(request):

    fy, date_from, date_to = report_period(request)

    adjustments = StockAdjustment.objects.filter(
        adjustment_date__gte=date_from,
        adjustment_date__lte=date_to
    ).select_related('material', 'product', 'created_by')

    return render(request, 'inventory/adjustment_list.html', {
        'adjustments': adjustments,
        'period': (date_from, date_to),
        'problems': reconciliation(),
    })


class _NothingToAdjust(Exception):
    pass


@company_required('STOCK', 'can_add')
def adjustment_create(request):

    form = StockAdjustmentForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():

        kind, item = form.cleaned_data['item']
        counted = form.cleaned_data['counted_qty']
        day = form.cleaned_data['adjustment_date']

        try:

            with transaction.atomic():

                item = type(item).objects.select_for_update().get(pk=item.pk)

                difference = counted - item.current_stock

                if difference == 0:
                    raise _NothingToAdjust

                adjustment = StockAdjustment.objects.create(
                    item_type=kind,
                    material=item if kind == 'MATERIAL' else None,
                    product=item if kind == 'PRODUCT' else None,
                    adjustment_date=day,
                    system_qty=item.current_stock,
                    counted_qty=counted,
                    difference=difference,
                    reason=form.cleaned_data['reason'],
                    remarks=form.cleaned_data['remarks'],
                    created_by=request.user,
                )

                change = (
                    change_material_stock if kind == 'MATERIAL'
                    else change_product_stock
                )

                change(item, difference, allow_negative=True, entry={
                    'date': day,
                    'txn_type': 'ADJUSTMENT',
                    'reference': f'Adjustment #{adjustment.pk}: '
                                 f'{adjustment.get_reason_display()}',
                    'user': request.user,
                    'source': adjustment,
                })

        except _NothingToAdjust:
            form.add_error(
                'counted_qty',
                'Counted quantity equals current stock; nothing to adjust.'
            )
        except InsufficientStock as e:
            form.add_error(None, str(e))
        else:
            messages.success(
                request,
                f'{item.name}: stock set to {counted} (change {difference}).'
            )
            return redirect('adjustment_list')

    return render(request, 'inventory/adjustment_create.html', {'form': form})


class _NegativeStock(Exception):
    pass


def _adjustment_change(adjustment, item):

    return (
        change_material_stock if adjustment.item_type == 'MATERIAL'
        else change_product_stock
    )


@company_required('STOCK', 'can_edit')
def adjustment_edit(request, pk):
    """Change the counted quantity, date, reason or remarks. The old
    difference is reversed in the ledger and the new one posted, so the
    stock ends up as if the adjustment had been entered correctly."""

    adjustment = get_object_or_404(
        StockAdjustment.objects.select_related('material', 'product'), pk=pk
    )

    form = StockAdjustmentEditForm(
        request.POST or None,
        adjustment=adjustment,
        initial={
            'adjustment_date': adjustment.adjustment_date,
            'counted_qty': adjustment.counted_qty,
            'reason': adjustment.reason,
            'remarks': adjustment.remarks,
        },
    )

    if request.method == 'POST' and form.is_valid():

        data = form.cleaned_data

        try:

            with transaction.atomic():

                adj = StockAdjustment.objects.select_for_update().get(pk=pk)
                model = RawMaterial if adj.item_type == 'MATERIAL' else Product
                item = model.objects.select_for_update().get(pk=adj.item.pk)
                change = _adjustment_change(adj, item)

                old_date, old_diff = adj.adjustment_date, adj.difference
                new_diff = data['counted_qty'] - adj.system_qty

                adj.adjustment_date = data['adjustment_date']
                adj.counted_qty = data['counted_qty']
                adj.difference = new_diff
                adj.reason = data['reason']
                adj.remarks = data['remarks']
                adj.save()

                if old_date != adj.adjustment_date or old_diff != new_diff:

                    change(item, -old_diff, allow_negative=True, entry={
                        'date': old_date,
                        'txn_type': 'ADJUSTMENT',
                        'reference': f'Reversal: Adjustment #{adj.pk} (edited)',
                        'user': request.user,
                        'source': adj,
                        'is_reversal': True,
                    })

                    change(item, new_diff, allow_negative=True, entry={
                        'date': adj.adjustment_date,
                        'txn_type': 'ADJUSTMENT',
                        'reference': f'Adjustment #{adj.pk}: '
                                     f'{adj.get_reason_display()} (edited)',
                        'user': request.user,
                        'source': adj,
                    })

                    if item.current_stock < 0:
                        raise _NegativeStock(
                            f'{item.name} would go to {item.current_stock} '
                            f'because stock has moved since this count.'
                        )

        except (InsufficientStock, _NegativeStock) as e:
            form.add_error(None, str(e))

        else:
            messages.success(
                request,
                f'Adjustment #{adjustment.pk} saved. {item.name} stock is now '
                f'{item.current_stock}.'
            )
            return redirect('adjustment_list')

    return render(request, 'inventory/adjustment_edit.html', {
        'form': form,
        'adjustment': adjustment,
    })


@require_POST
@company_required('STOCK', 'can_delete')
def adjustment_delete(request, pk):
    """Undo an adjustment: the difference is reversed in the ledger."""

    try:

        with transaction.atomic():

            adj = get_object_or_404(
                StockAdjustment.objects.select_for_update(), pk=pk
            )
            model = RawMaterial if adj.item_type == 'MATERIAL' else Product
            item = model.objects.select_for_update().get(pk=adj.item.pk)

            _adjustment_change(adj, item)(
                item, -adj.difference, allow_negative=False, entry={
                    'date': adj.adjustment_date,
                    'txn_type': 'ADJUSTMENT',
                    'reference': f'Reversal: Adjustment #{adj.pk} (deleted)',
                    'user': request.user,
                    'source': adj,
                    'is_reversal': True,
                }
            )

            adj.delete()

    except InsufficientStock as e:
        messages.error(request, f'Cannot delete the adjustment: {e}')

    else:
        messages.success(
            request,
            f'Adjustment deleted. {item.name} stock is back to {item.current_stock}.'
        )

    return redirect('adjustment_list')


# =====================================================
# SUPPLIER PAYMENTS & LEDGER (payables)
# =====================================================

@company_required('PAYMENT', 'can_view')
def supplier_payment_list(request):

    fy, date_from, date_to = report_period(request)

    payments = (
        SupplierPayment.objects
        .filter(payment_date__gte=date_from, payment_date__lte=date_to)
        .select_related('supplier', 'purchase', 'created_by')
    )

    supplier_id = request.GET.get('supplier')

    if supplier_id and supplier_id.isdigit():
        payments = payments.filter(supplier_id=supplier_id)

    payments = list(payments)

    return render(
        request,
        'inventory/supplier_payment_list.html',
        {
            'payments': payments,
            'suppliers': Supplier.objects.order_by('name'),
            'selected_supplier': supplier_id or '',
            'period': (date_from, date_to),
            'total': sum((p.amount for p in payments), Decimal('0')),
        }
    )


@company_required('PAYMENT', 'can_add')
def supplier_payment_create(request):

    initial = {}

    supplier_id = request.GET.get('supplier')
    purchase_id = request.GET.get('purchase')

    if purchase_id and purchase_id.isdigit():
        purchase = RawMaterialPurchase.objects.filter(pk=purchase_id).first()
        if purchase:
            initial['purchase'] = purchase.pk
            initial['supplier'] = purchase.supplier_id
            due = purchases_with_totals(
                RawMaterialPurchase.objects.filter(pk=purchase.pk)
            ).first().due
            if due > 0:
                initial['amount'] = due
    elif supplier_id and supplier_id.isdigit():
        initial['supplier'] = int(supplier_id)

    form = SupplierPaymentForm(
        request.POST or None,
        initial=initial
    )

    if form.is_valid():

        payment = form.save(commit=False)
        payment.created_by = request.user
        payment.save()

        messages.success(
            request,
            f'Payment of Rs. {payment.amount} to {payment.supplier} recorded.'
        )

        return redirect('supplier_ledger', payment.supplier_id)

    balances = {
        s.pk: s.balance for s in supplier_balances(include_inactive=False)
    }

    return render(
        request,
        'inventory/supplier_payment_create.html',
        {
            'form': form,
            'balances': balances,
        }
    )


@require_POST
@company_required('PAYMENT', 'can_delete')
def supplier_payment_delete(request, pk):

    payment = get_object_or_404(SupplierPayment, pk=pk)

    supplier_id = payment.supplier_id

    payment.delete()

    messages.success(request, 'Supplier payment deleted.')

    return redirect('supplier_ledger', supplier_id)


@company_required('PURCHASE', 'can_view')
def supplier_ledger_view(request, pk):

    supplier = get_object_or_404(Supplier, pk=pk)

    fy, date_from, date_to = report_period(request)

    opening, rows, totals = supplier_ledger(supplier, date_from, date_to)

    if request.GET.get('export') == 'csv':
        data = [[date_from, 'OPENING', '', 'Opening balance', '', '', opening]]
        data += [
            [r['date'], r['type'], r['reference'], r['description'],
             r['debit'] or '', r['credit'] or '', r['balance']]
            for r in rows
        ]
        data.append(['', '', '', 'Total', totals['debit'], totals['credit'],
                     totals['closing']])
        return csv_response(
            f'supplier_ledger_{supplier.name}_{date_from}_{date_to}',
            ['Date', 'Type', 'Reference', 'Description',
             'Paid (Dr)', 'Purchased (Cr)', 'Balance payable'],
            data,
        )

    return render(
        request,
        'inventory/supplier_ledger.html',
        {
            'supplier': supplier,
            'opening': opening,
            'rows': rows,
            'totals': totals,
            'period': (date_from, date_to),
        }
    )


@company_required('PAYMENT', 'can_view')
def supplier_payable_report(request):

    fy, date_from, date_to = report_period(request)

    suppliers = supplier_balances(date_to=date_to)

    if request.GET.get('due_only'):
        suppliers = [s for s in suppliers if s.balance > 0]

    totals = {
        'opening': sum((s.opening_balance for s in suppliers), Decimal('0')),
        'purchased': sum((s.purchased for s in suppliers), Decimal('0')),
        'paid': sum((s.paid for s in suppliers), Decimal('0')),
        'balance': sum((s.balance for s in suppliers), Decimal('0')),
    }

    if request.GET.get('export') == 'csv':
        return csv_response(
            f'supplier_payables_{date_to}',
            ['Supplier', 'Phone', 'Opening', 'Purchased', 'Paid', 'Balance payable'],
            [[s.name, s.phone or '', s.opening_balance, s.purchased, s.paid,
              s.balance] for s in suppliers]
            + [['Total', '', totals['opening'], totals['purchased'],
                totals['paid'], totals['balance']]],
        )

    return render(
        request,
        'inventory/supplier_payable_report.html',
        {
            'suppliers': suppliers,
            'totals': totals,
            'period': (date_from, date_to),
            'due_only': bool(request.GET.get('due_only')),
        }
    )


# =====================================================
# DISPATCH TRANSIT LOSS & RETURNS
# =====================================================

@company_required('DISPATCH', 'can_view')
def dispatch_loss_report(request):
    """Wasted, leakage and returned goods per dispatch, as reported by
    dealers when they approved. Wasted + leakage is the company's loss."""

    fy, date_from, date_to = report_period(request)

    rows = (
        DispatchItem.objects
        .filter(
            dispatch__status__in=('APPROVED', 'PARTIAL'),
            dispatch__dispatch_date__gte=date_from,
            dispatch__dispatch_date__lte=date_to,
        )
        .filter(
            Q(damaged_qty__gt=0) | Q(leakage_qty__gt=0) | Q(returned_qty__gt=0)
        )
        .select_related('dispatch', 'dispatch__dealer', 'product')
        .order_by('-dispatch__dispatch_date', '-dispatch_id', 'id')
    )

    dealer_id = request.GET.get('dealer', '')

    if dealer_id.isdigit():
        rows = rows.filter(dispatch__dealer_id=dealer_id)

    rows = list(rows)

    totals = {k: Decimal('0') for k in
              ('wasted', 'leakage', 'returned', 'loss_value', 'returned_value')}

    for r in rows:
        r.loss_value = (r.damaged_qty + r.leakage_qty) * r.rate
        r.returned_value = r.returned_qty * r.rate
        totals['wasted'] += r.damaged_qty
        totals['leakage'] += r.leakage_qty
        totals['returned'] += r.returned_qty
        totals['loss_value'] += r.loss_value
        totals['returned_value'] += r.returned_value

    if request.GET.get('export') == 'csv':
        return csv_response(
            f'dispatch_loss_{date_from}_{date_to}',
            ['Date', 'Dispatch', 'Dealer', 'Product', 'Dispatched', 'Wasted',
             'Leakage', 'Returned', 'Rate', 'Loss value', 'Returned value',
             'Dealer remarks'],
            [[r.dispatch.dispatch_date, r.dispatch.dispatch_no,
              r.dispatch.dealer.name, r.product.name, r.dispatched_qty,
              r.damaged_qty, r.leakage_qty, r.returned_qty, r.rate,
              r.loss_value, r.returned_value, r.dispatch.receipt_remarks]
             for r in rows],
        )

    from dealers.models import Dealer

    return render(request, 'inventory/dispatch_loss_report.html', {
        'rows': rows,
        'totals': totals,
        'period': (date_from, date_to),
        'dealers': Dealer.objects.order_by('name'),
        'selected_dealer': dealer_id,
    })

