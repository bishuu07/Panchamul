from django.conf import settings
from django.db import models, transaction
from django.db.models.signals import post_delete

from .stock import change_material_stock, change_product_stock


class StockMovementMixin:
    """
    For rows that move raw-material or product stock.

    Subclasses set:
      stock_target     'material' or 'product'
      stock_fk         name of the FK to RawMaterial / Product
      stock_qty_field  name of the quantity field
      stock_direction  +1 adds to stock, -1 removes from stock

    Creating a row applies its effect, editing it applies only the
    difference, and deleting it (directly or by cascade) reverses it.
    """

    stock_target = 'material'
    stock_fk = 'raw_material'
    stock_qty_field = 'quantity'
    stock_direction = 1

    def _stock_state(self):
        return (
            getattr(self, f'{self.stock_fk}_id'),
            getattr(self, self.stock_qty_field),
        )

    # Ledger: subclasses set ledger_type and implement ledger_info(),
    # returning (date, reference text, user).
    ledger_type = 'OTHER'

    def ledger_info(self):
        return None, '', None

    def _ledger_entry(self, reversal):

        day, reference, user = self.ledger_info()

        if reversal:
            reference = f'Reversal: {reference}'

        return {
            'date': day,
            'txn_type': self.ledger_type,
            'reference': reference,
            'user': user,
            'source': self,
            'is_reversal': reversal,
        }

    def _apply_stock(self, target_id, qty, sign, allow_negative):

        model = RawMaterial if self.stock_target == 'material' else Product

        target = model.objects.filter(pk=target_id).first()

        if target is None:
            return

        change = (
            change_material_stock
            if self.stock_target == 'material'
            else change_product_stock
        )

        change(
            target,
            sign * self.stock_direction * qty,
            allow_negative,
            entry=self._ledger_entry(reversal=sign < 0),
        )

    def save(self, *args, **kwargs):

        old = None

        if self.pk:
            old = (
                type(self).objects
                .filter(pk=self.pk)
                .values_list(f'{self.stock_fk}_id', self.stock_qty_field)
                .first()
            )

        new = self._stock_state()

        with transaction.atomic():

            super().save(*args, **kwargs)

            if old == new:
                return

            if old:
                self._apply_stock(old[0], old[1], -1, allow_negative=True)

            self._apply_stock(new[0], new[1], 1, allow_negative=False)

    def reverse_stock(self):

        target_id, qty = self._stock_state()

        self._apply_stock(target_id, qty, -1, allow_negative=True)


def _reverse_stock_on_delete(sender, instance, **kwargs):
    instance.reverse_stock()


class RawMaterial(models.Model):

    UNIT_CHOICES = (
        ('PCS', 'Pieces'),
        ('KG', 'Kilogram'),
        ('ROLL', 'Roll'),
        ('LTR', 'Liter'),
    )

    name = models.CharField(
        max_length=200
    )

    unit = models.CharField(
        max_length=20,
        choices=UNIT_CHOICES
    )

    current_stock = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    minimum_stock = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    is_active = models.BooleanField(
        default=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return self.name
    
class ProductionIssue(StockMovementMixin, models.Model):

    stock_target = 'material'
    stock_fk = 'material'
    stock_qty_field = 'quantity'
    stock_direction = -1
    ledger_type = 'ISSUE'

    def ledger_info(self):
        return self.issue_date, f'Production issue #{self.pk}', self.issued_by

    material = models.ForeignKey(
        RawMaterial,
        on_delete=models.CASCADE
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    issue_date = models.DateField()

    remarks = models.TextField(
        blank=True,
        null=True
    )

    issued_by = models.ForeignKey(
        'accounts.User',
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )


class ProductionReturn(StockMovementMixin, models.Model):

    stock_target = 'material'
    stock_fk = 'material'
    stock_qty_field = 'quantity'
    stock_direction = 1
    ledger_type = 'MATERIAL_RETURN'

    def ledger_info(self):
        return self.return_date, f'Production return #{self.pk}', None

    material = models.ForeignKey(
        RawMaterial,
        on_delete=models.CASCADE
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    return_date = models.DateField()

    remarks = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )


class Supplier(models.Model):

    name = models.CharField(
        max_length=200
    )

    phone = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    email = models.EmailField(
        blank=True,
        null=True
    )

    address = models.TextField(
        blank=True,
        null=True
    )

    # Amount the company already owed this supplier before it started
    # using the system (negative = advance paid to the supplier).
    opening_balance = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    is_active = models.BooleanField(
        default=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return self.name


class RawMaterialPurchase(models.Model):

    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.CASCADE
    )

    invoice_number = models.CharField(
        max_length=100
    )

    purchase_date = models.DateField()

    # Off for bills that are not stock, e.g. food or other expenses.
    # Their items have a description instead of a raw material, so they
    # never touch stock, but they still count in the supplier's balance.
    manage_stock = models.BooleanField(
        default=True,
        verbose_name='Manage stock',
        help_text='Untick for bills that should not go into stock (e.g. food bills).'
    )

    remarks = models.TextField(
        blank=True,
        null=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return self.invoice_number


class SupplierPayment(models.Model):
    """Money the company paid to a supplier.

    ``purchase`` is optional: a payment can settle one invoice or be paid
    on account. The supplier ledger is built from purchases and these
    payments, so editing or deleting either keeps balances correct.
    """

    PAYMENT_METHODS = (
        ('CASH', 'Cash'),
        ('BANK', 'Bank Transfer'),
        ('FONEPAY', 'Fonepay'),
        ('CHEQUE', 'Cheque'),
        ('OTHER', 'Other'),
    )

    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name='payments'
    )

    purchase = models.ForeignKey(
        RawMaterialPurchase,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payments'
    )

    payment_date = models.DateField()

    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2
    )

    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHODS,
        default='CASH'
    )

    reference_no = models.CharField(
        max_length=100,
        blank=True
    )

    remarks = models.TextField(
        blank=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ['-payment_date', '-id']

    def __str__(self):
        return f'{self.supplier} - {self.amount}'


class RawMaterialPurchaseItem(StockMovementMixin, models.Model):

    stock_target = 'material'
    stock_fk = 'raw_material'
    stock_qty_field = 'quantity'
    stock_direction = 1
    ledger_type = 'PURCHASE'

    def ledger_info(self):
        p = self.purchase
        return (
            p.purchase_date,
            f'Purchase {p.invoice_number} ({p.supplier.name})',
            p.created_by,
        )

    purchase = models.ForeignKey(
        RawMaterialPurchase,
        on_delete=models.CASCADE,
        related_name='items'
    )

    # Empty for non-stock bills (purchase.manage_stock = False). With no
    # material, StockMovementMixin has nothing to move, so stock and the
    # material ledger are left alone.
    raw_material = models.ForeignKey(
        RawMaterial,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    # What was bought on a non-stock bill, e.g. "Staff lunch".
    description = models.CharField(
        max_length=200,
        blank=True
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    rate = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    @property
    def item_name(self):
        return self.raw_material.name if self.raw_material_id else self.description

    def __str__(self):
        return self.item_name


class MaterialIssue(models.Model):

    issue_date = models.DateField()

    remarks = models.TextField(
        blank=True,
        null=True
    )

    issued_by = models.ForeignKey(
        'accounts.User',
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return f"Issue #{self.id}"
    

class MaterialIssueItem(StockMovementMixin, models.Model):

    stock_target = 'material'
    stock_fk = 'raw_material'
    stock_qty_field = 'quantity'
    stock_direction = -1
    ledger_type = 'ISSUE'

    def ledger_info(self):
        i = self.issue
        return i.issue_date, f'Material issue #{i.pk}', i.issued_by

    issue = models.ForeignKey(
        MaterialIssue,
        on_delete=models.CASCADE,
        related_name='items'
    )

    raw_material = models.ForeignKey(
        RawMaterial,
        on_delete=models.CASCADE
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    def __str__(self):
        return self.raw_material.name
    

class MaterialReturn(models.Model):

    return_date = models.DateField()

    remarks = models.TextField(
        blank=True,
        null=True
    )

    created_by = models.ForeignKey(
        'accounts.User',
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return f"Return #{self.id}"
    

class MaterialReturnItem(StockMovementMixin, models.Model):

    stock_target = 'material'
    stock_fk = 'raw_material'
    stock_qty_field = 'quantity'
    stock_direction = 1
    ledger_type = 'MATERIAL_RETURN'

    def ledger_info(self):
        r = self.material_return
        return r.return_date, f'Material return #{r.pk}', r.created_by

    material_return = models.ForeignKey(
        MaterialReturn,
        on_delete=models.CASCADE,
        related_name='items'
    )

    raw_material = models.ForeignKey(
        RawMaterial,
        on_delete=models.CASCADE
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    def __str__(self):
        return self.raw_material.name


class Product(models.Model):

    UNIT_CHOICES = (
        ('PCS', 'Pieces'),
        ('BOX', 'Box'),
        ('LTR', 'Liter'),
    )

    name = models.CharField(
        max_length=200
    )

   

    unit = models.CharField(
        max_length=20,
        choices=UNIT_CHOICES
    )

    current_stock = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    minimum_stock = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )
    

  

    is_active = models.BooleanField(
        default=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return self.name
    
class Production(models.Model):

    batch_number = models.CharField(
        max_length=100
    )

    production_date = models.DateField()

    remarks = models.TextField(
        blank=True,
        null=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return self.batch_number
    

class ProductionItem(StockMovementMixin, models.Model):

    stock_target = 'product'
    stock_fk = 'product'
    stock_qty_field = 'quantity_produced'
    stock_direction = 1
    ledger_type = 'PRODUCTION'

    def ledger_info(self):
        p = self.production
        return p.production_date, f'Production batch {p.batch_number}', p.created_by

    production = models.ForeignKey(
        Production,
        on_delete=models.CASCADE,
        related_name='items'
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE
    )

    quantity_produced = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    quantity_wasted = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    def __str__(self):
        return self.product.name


class DealerStock(models.Model):

    dealer = models.ForeignKey(
        'dealers.Dealer',
        on_delete=models.CASCADE
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:

        unique_together = (
            'dealer',
            'product'
        )

    def __str__(self):

        return f"{self.dealer.name} - {self.product.name}"
    

class Dispatch(models.Model):

    STATUS_CHOICES = (
        ('PENDING', 'Pending'),
        ('APPROVED', 'Approved'),
        ('PARTIAL', 'Partially Received'),
    )

    dealer = models.ForeignKey(
        'dealers.Dealer',
        on_delete=models.CASCADE
    )
    

    dispatch_no = models.CharField(
        max_length=100,
        unique=True
    )

    dispatch_date = models.DateField()

    remarks = models.TextField(
        blank=True,
        null=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='PENDING'
    )
    dealer_approved_by = models.ForeignKey(
    'accounts.User',
    on_delete=models.SET_NULL,
    null=True,
    blank=True,
    related_name='approved_dispatches'
)

    approved_at = models.DateTimeField(
        null=True,
        blank=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )
    total_amount = models.DecimalField(
    max_digits=12,
    decimal_places=2,
    default=0
    )

    # What the dealer is charged once they approve: received qty x rate.
    # Wasted and leakage are a company loss; returned goods go back to
    # company stock. Set by inventory/dispatch_receipt.py.
    charged_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    # Dealer's note when approving (e.g. what happened to wasted goods).
    receipt_remarks = models.TextField(
        blank=True
    )

    def __str__(self):
        return self.dispatch_no
    

class DispatchItem(models.Model):

    dispatch = models.ForeignKey(
        Dispatch,
        on_delete=models.CASCADE,
        related_name='items'
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE
    )

    dispatched_qty = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    rate = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    received_qty = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    # Shown to users as "Wasted".
    damaged_qty = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    returned_qty = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    leakage_qty = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    def __str__(self):
        return self.product.name
    

class StockLedger(models.Model):

    TRANSACTION_TYPES = (
        ('PURCHASE', 'Purchase'),
        ('ISSUE', 'Issue'),
        ('RETURN', 'Return'),
        ('PRODUCTION', 'Production'),
        ('DISPATCH', 'Dispatch'),
        ('SALE', 'Sale'),
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE
    )

    transaction_type = models.CharField(
        max_length=20,
        choices=TRANSACTION_TYPES
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    balance_after = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    remarks = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return f"{self.product.name} - {self.transaction_type}"


class InventoryLedger(models.Model):
    """One row per change to company raw-material or finished-goods stock.

    ``date`` is the business date of the document (purchase date, sale
    date ...), so stock can be reported for any period or fiscal year.
    Edits and deletions are recorded as reversal rows; nothing is
    overwritten.
    """

    ITEM_TYPES = (
        ('MATERIAL', 'Raw Material'),
        ('PRODUCT', 'Finished Product'),
    )

    TXN_TYPES = (
        ('OPENING', 'Opening Balance'),
        ('PURCHASE', 'Purchase'),
        ('ISSUE', 'Issue to Production'),
        ('MATERIAL_RETURN', 'Return from Production'),
        ('PRODUCTION', 'Production Output'),
        ('DISPATCH', 'Dispatch to Dealer'),
        ('DEALER_RETURN', 'Return from Dealer'),
        ('DISPATCH_RETURN', 'Returned on Dispatch Receipt'),
        ('SALE', 'Direct Sale'),
        ('SALE_RETURN', 'Sales Return'),
        ('ADJUSTMENT', 'Stock Adjustment'),
        ('SPONSOR', 'Sponsorship'),
        ('OTHER', 'Other'),
    )

    item_type = models.CharField(max_length=10, choices=ITEM_TYPES)

    material = models.ForeignKey(
        RawMaterial,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='ledger_entries'
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='ledger_entries'
    )

    date = models.DateField(db_index=True)

    txn_type = models.CharField(max_length=20, choices=TXN_TYPES)

    qty_in = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    qty_out = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    # Stock on hand right after this row was posted.
    balance_after = models.DecimalField(max_digits=14, decimal_places=2)

    reference = models.CharField(max_length=255, blank=True)

    source_model = models.CharField(max_length=60, blank=True)

    source_id = models.PositiveIntegerField(null=True, blank=True)

    is_reversal = models.BooleanField(default=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', 'id']
        indexes = [
            models.Index(fields=['item_type', 'date']),
        ]

    @property
    def item(self):
        return self.material if self.item_type == 'MATERIAL' else self.product

    @property
    def net(self):
        return self.qty_in - self.qty_out


class StockAdjustment(models.Model):
    """Physical stock count: sets stock to the counted quantity and posts
    the difference to the ledger."""

    REASONS = (
        ('COUNT', 'Physical count difference'),
        ('DAMAGE', 'Damaged / expired'),
        ('LOSS', 'Loss / theft'),
        ('FOUND', 'Found / excess'),
        ('CORRECTION', 'Data entry correction'),
        ('OTHER', 'Other'),
    )

    item_type = models.CharField(
        max_length=10,
        choices=InventoryLedger.ITEM_TYPES
    )

    material = models.ForeignKey(
        RawMaterial,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    adjustment_date = models.DateField()

    system_qty = models.DecimalField(max_digits=14, decimal_places=2)

    counted_qty = models.DecimalField(max_digits=14, decimal_places=2)

    difference = models.DecimalField(max_digits=14, decimal_places=2)

    reason = models.CharField(max_length=20, choices=REASONS)

    remarks = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-adjustment_date', '-id']

    @property
    def item(self):
        return self.material if self.item_type == 'MATERIAL' else self.product


for _model in (
    ProductionIssue,
    ProductionReturn,
    RawMaterialPurchaseItem,
    MaterialIssueItem,
    MaterialReturnItem,
    ProductionItem,
):
    post_delete.connect(_reverse_stock_on_delete, sender=_model)
