from django.db import models
from django.conf import settings




class Dealer(models.Model):

    name = models.CharField(max_length=200)

    address = models.TextField()

    phone = models.CharField(max_length=20)

    email = models.EmailField(
        blank=True,
        null=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='dealers'
    )

    # What the dealer already owed the company before it started using
    # the system (negative = the dealer paid in advance).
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

    # Where the daily sales report is emailed (owners, partners ...).
    # One address per line; see report_email_list.
    report_emails = models.TextField(
        blank=True,
        help_text='Daily report emails, one per line.'
    )

    @property
    def report_email_list(self):
        return [e.strip() for e in self.report_emails.splitlines() if e.strip()]

    def __str__(self):
        return self.name
    

class DealerProfile(models.Model):

    dealer = models.OneToOneField(
        Dealer,
        on_delete=models.CASCADE
    )

    admin_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        limit_choices_to={'role': 'DEALER_ADMIN'}
    )

    def __str__(self):
        return self.dealer.name
    



class DealerPayment(models.Model):
    """Money a dealer paid to the company.

    This is the only dealer payment record. The company enters payments
    as CONFIRMED. A dealer enters them from the portal as PENDING; they
    count in the ledger only after the company confirms them, so the same
    payment can't be counted twice.
    """

    PAYMENT_MODES = (
        ('CASH', 'Cash'),
        ('BANK', 'Bank Transfer'),
        ('FONEPAY', 'Fonepay'),
        ('CHEQUE', 'Cheque'),
        ('ONLINE', 'Online'),
        ('OTHER', 'Other'),
    )

    STATUS_CHOICES = (
        ('PENDING', 'Pending confirmation'),
        ('CONFIRMED', 'Confirmed'),
        ('REJECTED', 'Rejected'),
    )

    SOURCE_CHOICES = (
        ('COMPANY', 'Entered by company'),
        ('DEALER', 'Entered by dealer'),
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='CONFIRMED'
    )

    source = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default='COMPANY'
    )

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_dealer_payments'
    )

    reviewed_at = models.DateTimeField(
        null=True,
        blank=True
    )

    review_note = models.CharField(
        max_length=255,
        blank=True
    )

    dealer = models.ForeignKey(
        Dealer,
        on_delete=models.CASCADE
    )

    payment_date = models.DateField()

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    payment_mode = models.CharField(
        max_length=20,
        choices=PAYMENT_MODES
    )

    reference_no = models.CharField(
        max_length=100,
        blank=True,
        null=True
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
        return f"{self.dealer.name} - {self.amount}"
    

class DealerLedger(models.Model):
    """DEPRECATED - no longer written or read.

    The dealer ledger is now calculated from dispatches, dealer returns and
    confirmed payments (see dealers/ledger.py). Kept so old rows stay in
    the database.
    """

    ENTRY_CHOICES = (
        ('DISPATCH', 'Dispatch'),
        ('PAYMENT', 'Payment'),
    )

    dealer = models.ForeignKey(
        Dealer,
        on_delete=models.CASCADE
    )

    entry_type = models.CharField(
        max_length=20,
        choices=ENTRY_CHOICES
    )

    reference = models.CharField(
        max_length=100,
        blank=True,
        null=True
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

    balance = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return self.dealer.name


class DealerReturn(models.Model):

    dealer = models.ForeignKey(
        'Dealer',
        on_delete=models.CASCADE
    )

    return_no = models.CharField(
        max_length=100,
        unique=True
    )

    return_date = models.DateField()

    remarks = models.TextField(
        blank=True,
        null=True
    )

    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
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
    

class DealerReturnItem(models.Model):

    dealer_return = models.ForeignKey(
        DealerReturn,
        on_delete=models.CASCADE,
        related_name='items'
        )

    product = models.ForeignKey(
        'inventory.Product',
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

class DealerStaff(models.Model):
    """A login that works for one dealer (counter, vehicle, accounts ...).

    The dealer admin creates staff from the portal and chooses what each
    one may see and do through DealerStaffPermission."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='dealer_staff'
    )

    dealer = models.ForeignKey(
        Dealer,
        on_delete=models.CASCADE,
        related_name='staff_members'
    )

    designation = models.CharField(
        max_length=100,
        blank=True
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['user__username']

    def __str__(self):
        return f'{self.user} ({self.dealer})'


class DealerStaffPermission(models.Model):

    MODULES = (
        ('SALES', 'Counter Sales & Sales Returns'),
        ('CUSTOMER', 'Customers, Customer Payments & Ledger'),
        ('VEHICLE', 'Vehicles, Vehicle Dispatches & Trips'),
        ('DISPATCH', 'Company Dispatch Approval'),
        ('STOCK', 'Dealer Stock'),
        ('SPONSOR', 'Sponsor'),
        ('EXPENSE', 'Expenses'),
        ('COMPANY_ACCOUNT', 'Company Ledger & Payments to Company'),
        ('REPORT', 'Reports & Dashboard Figures'),
    )

    ACTIONS = ('can_view', 'can_add', 'can_edit', 'can_delete')

    staff = models.ForeignKey(
        DealerStaff,
        on_delete=models.CASCADE,
        related_name='permissions'
    )

    module = models.CharField(max_length=30, choices=MODULES)

    can_view = models.BooleanField(default=False)
    can_add = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)

    class Meta:
        unique_together = ('staff', 'module')

    def save(self, *args, **kwargs):
        if self.can_add or self.can_edit or self.can_delete:
            self.can_view = True
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.staff} {self.module}'
