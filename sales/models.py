from django.db import models
from inventory.models import Product
from django.conf import settings


class Customer(models.Model):

    name = models.CharField(max_length=200)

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

    opening_balance = models.DecimalField(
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
    

class Sale(models.Model):

    STATUS_CHOICES = (
        ('UNPAID', 'Unpaid'),
        ('PARTIAL', 'Partial'),
        ('PAID', 'Paid'),
    )

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE
    )

    invoice_no = models.CharField(
        max_length=100,
        unique=True
    )

    sale_date = models.DateField()

    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    paid_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    due_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='UNPAID'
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
        return self.invoice_no

class SaleItem(models.Model):

    sale = models.ForeignKey(
        Sale,
        on_delete=models.CASCADE,
        related_name='items'
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE
    )

    # Charged quantity
    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    # Free quantity
    bonus_quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    rate = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    returned_qty = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    def __str__(self):
        return self.product.name
    

class CustomerLedger(models.Model):

    ENTRY_TYPES = (
        ('SALE', 'Sale'),
        ('PAYMENT', 'Payment'),
    )

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE
    )

    entry_type = models.CharField(
        max_length=20,
        choices=ENTRY_TYPES
    )

    debit = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    credit = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    bonus_quantity = models.DecimalField(
        max_digits=12,
        decimal_places=0,
        default=0
    )

    balance = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    reference = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    remarks = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return (
            f"{self.customer.name} - "
            f"{self.entry_type}"
        )


class CustomerPayment(models.Model):

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE
    )

    payment_date = models.DateField()

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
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
        return self.customer.name
    

class SalesReturn(models.Model):

    return_no = models.CharField(
        max_length=100,
        unique=True
    )

    sale = models.ForeignKey(
        Sale,
        on_delete=models.CASCADE
    )

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE
    )

    return_date = models.DateField()

    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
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
        return self.return_no
    

class SalesReturnItem(models.Model):

    sales_return = models.ForeignKey(
        SalesReturn,
        on_delete=models.CASCADE,
        related_name='items' 
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE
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

    def __str__(self):
        return self.product.name
    


from django.db.models.signals import post_delete  # noqa: E402

from inventory.models import StockMovementMixin, _reverse_stock_on_delete  # noqa: E402


class CompanySponsor(StockMovementMixin, models.Model):
    """Goods the company gives away free as sponsorship (events, clubs,
    customers, promotions). Takes the quantity out of finished stock and
    posts a SPONSOR row to the stock ledger; editing applies the
    difference and deleting puts the goods back."""

    stock_target = 'product'
    stock_fk = 'product'
    stock_qty_field = 'quantity'
    stock_direction = -1
    ledger_type = 'SPONSOR'

    def ledger_info(self):
        return (
            self.sponsor_date,
            f'Sponsor #{self.pk}: {self.recipient_name}',
            self.created_by,
        )

    sponsor_date = models.DateField()

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='company_sponsors'
    )

    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sponsors',
        help_text='Optional: pick a customer if the sponsor went to one.'
    )

    recipient = models.CharField(
        max_length=200,
        blank=True,
        help_text='Event, club, school or person (if not a customer).'
    )

    purpose = models.CharField(
        max_length=300,
        blank=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-sponsor_date', '-id']

    @property
    def recipient_name(self):
        if self.customer_id:
            return self.customer.name
        return self.recipient or '-'

    def __str__(self):
        return f'{self.product} x {self.quantity} -> {self.recipient_name}'


post_delete.connect(_reverse_stock_on_delete, sender=CompanySponsor)
