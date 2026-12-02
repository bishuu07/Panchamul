from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):

    ROLE_CHOICES = (
        ('SUPER_ADMIN', 'Super Admin'),
        ('COMPANY_STAFF', 'Company Staff'),
        ('DEALER_ADMIN', 'Dealer Admin'),
        ('DEALER_STAFF', 'Dealer Staff'),
    )

    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES
    )

    phone = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )
    is_active_user = models.BooleanField(
        default=True
    )

    def __str__(self):
        return self.username
    

class ModulePermission(models.Model):

    MODULES = (
        ('DEALER', 'Dealers'),
        ('PRODUCT', 'Products & Raw Materials'),
        ('PURCHASE', 'Suppliers & Purchases'),
        ('PRODUCTION', 'Production (Issue, Return, Output)'),
        ('STOCK', 'Stock, Ledger & Adjustments'),
        ('DISPATCH', 'Dispatch & Dealer Stock'),
        ('SALES', 'Sales & Customers'),
        ('PAYMENT', 'Payments & Outstanding'),
        ('EXPENSE', 'Expenses'),
        ('REPORT', 'Reports'),
    )

    ACTIONS = ('can_view', 'can_add', 'can_edit', 'can_delete')

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE
    )

    module = models.CharField(
        max_length=50,
        choices=MODULES
    )

    can_view = models.BooleanField(default=False)

    can_add = models.BooleanField(default=False)

    can_edit = models.BooleanField(default=False)

    can_delete = models.BooleanField(default=False)

    class Meta:
        unique_together = (
            'user',
            'module'
        )

    def __str__(self):
        flags = ''.join(
            letter if getattr(self, action) else '-'
            for letter, action in zip('VAED', self.ACTIONS)
        )
        return f'{self.user} {self.module} [{flags}]'

    def save(self, *args, **kwargs):
        # Adding, editing or deleting is useless without seeing the list.
        if self.can_add or self.can_edit or self.can_delete:
            self.can_view = True
        super().save(*args, **kwargs)


class PermissionLog(models.Model):
    """Who changed whose permissions, and what changed."""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='permission_logs'
    )

    changed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='permission_changes_made'
    )

    summary = models.TextField()

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class CompanyNotification(models.Model):
    """An alert for the company side (shared inbox).

    Shown to the super admin and to company staff who can view
    ``module``. Marking it read marks it read for everyone.
    """

    KINDS = (
        ('DISPATCH_RECEIPT', 'Dispatch approved by dealer'),
        ('DISPATCH_EDIT', 'Dispatch receipt edited by dealer'),
        ('DEALER_PAYMENT', 'Dealer payment to confirm'),
    )

    kind = models.CharField(max_length=30, choices=KINDS)

    # ModulePermission module a staff member needs to see this.
    module = models.CharField(max_length=50)

    title = models.CharField(max_length=200)

    message = models.TextField(blank=True)

    url = models.CharField(max_length=300, blank=True)

    # Highlighted in the list (e.g. a dispatch with wasted/leakage/returns).
    needs_attention = models.BooleanField(default=False)

    dealer = models.ForeignKey(
        'dealers.Dealer',
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    read_at = models.DateTimeField(null=True, blank=True)

    read_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+'
    )

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return self.title
