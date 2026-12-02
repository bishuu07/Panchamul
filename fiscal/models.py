from django.conf import settings
from django.db import models


class FiscalYear(models.Model):
    """A Nepal fiscal year (1 Shrawan - end of Ashadh).

    Exactly one year is ``is_current``; it moves to the next year
    automatically once the current year's end date has passed.

    An OPEN year still accepts entries dated inside it (late bills, audit
    corrections). Closing a year locks it: entries dated inside a CLOSED
    year are rejected, and a closing stock snapshot plus a backup are kept.
    """

    STATUS_CHOICES = (
        ('OPEN', 'Open'),
        ('CLOSED', 'Closed'),
    )

    bs_year = models.PositiveIntegerField(
        unique=True,
        help_text='BS year the fiscal year starts in, e.g. 2083 for 2083/84.'
    )

    name = models.CharField(max_length=20)

    start_date = models.DateField()

    end_date = models.DateField()

    is_current = models.BooleanField(default=False)

    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default='OPEN'
    )

    closed_at = models.DateTimeField(null=True, blank=True)

    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='closed_fiscal_years'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-start_date']

    def __str__(self):
        return f'FY {self.name}'

    @property
    def is_closed(self):
        return self.status == 'CLOSED'

    def contains(self, day):
        return self.start_date <= day <= self.end_date


class ClosingStock(models.Model):
    """Stock on hand at the end of a fiscal year, recorded when it closes."""

    ITEM_TYPES = (
        ('MATERIAL', 'Raw Material'),
        ('PRODUCT', 'Finished Product'),
        ('DEALER', 'Dealer Stock'),
    )

    fiscal_year = models.ForeignKey(
        FiscalYear,
        on_delete=models.CASCADE,
        related_name='closing_stock'
    )

    item_type = models.CharField(max_length=10, choices=ITEM_TYPES)

    material = models.ForeignKey(
        'inventory.RawMaterial',
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    product = models.ForeignKey(
        'inventory.Product',
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    dealer = models.ForeignKey(
        'dealers.Dealer',
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    # Names are copied so the snapshot still reads correctly if the
    # item is renamed or removed later.
    item_name = models.CharField(max_length=200)

    dealer_name = models.CharField(max_length=200, blank=True)

    unit = models.CharField(max_length=20, blank=True)

    quantity = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        ordering = ['item_type', 'dealer_name', 'item_name']


class BackupRecord(models.Model):

    KIND_CHOICES = (
        ('FULL', 'Full database'),
        ('FISCAL_YEAR', 'Fiscal year data'),
    )

    kind = models.CharField(max_length=20, choices=KIND_CHOICES)

    fiscal_year = models.ForeignKey(
        FiscalYear,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='backups'
    )

    file_name = models.CharField(max_length=255, unique=True)

    size = models.PositiveBigIntegerField(default=0)

    note = models.CharField(max_length=255, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.file_name
