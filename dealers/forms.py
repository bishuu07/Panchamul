from django import forms

from fiscal.forms import LockedPeriodMixin
from .models import Dealer, DealerPayment


class DealerForm(forms.ModelForm):

    class Meta:
        model = Dealer

        fields = [
            'name',
            'address',
            'phone',
            'email',
            'opening_balance',
            'report_emails',
            'is_active'
        ]

        labels = {
            'opening_balance': 'Opening balance owed to company (Rs.)',
            'report_emails': 'Daily report emails',
        }

        widgets = {
            'report_emails': forms.Textarea(attrs={
                'rows': 3,
                'placeholder': 'owner@example.com\npartner@example.com',
            }),
        }

        help_texts = {
            'report_emails': (
                'Who gets the daily sales report when the last vehicle '
                'dispatch of the day is closed. Add as many as you like, '
                'one per line (commas also work).'
            ),
            'opening_balance': (
                'What this dealer already owed before using the system. '
                'Use a negative amount for an advance paid by the dealer.'
            ),
        }


def _clean_report_emails(self):
    """Accept addresses separated by new lines, commas, semicolons or
    spaces; check each one and store them one per line."""

    from django.core.validators import validate_email
    import re

    raw = self.cleaned_data.get('report_emails') or ''
    emails = []
    bad = []

    for part in re.split(r'[\s,;]+', raw):
        part = part.strip()
        if not part:
            continue
        try:
            validate_email(part)
        except forms.ValidationError:
            bad.append(part)
            continue
        if part.lower() not in [e.lower() for e in emails]:
            emails.append(part)

    if bad:
        raise forms.ValidationError(
            'Not a valid email: ' + ', '.join(bad)
        )

    if len(emails) > 20:
        raise forms.ValidationError('Add at most 20 report emails.')

    return '\n'.join(emails)


DealerForm.clean_report_emails = _clean_report_emails


class DealerPaymentForm(LockedPeriodMixin, forms.ModelForm):

    locked_date_field = 'payment_date'

    class Meta:

        model = DealerPayment

        fields = [
            'dealer',
            'payment_date',
            'amount',
            'payment_mode',
            'reference_no',
            'remarks'
        ]

        widgets = {
            'payment_date': forms.DateInput(attrs={'type': 'date'}),
            'remarks': forms.Textarea(attrs={'rows': 2}),
        }

    def clean_amount(self):
        amount = self.cleaned_data['amount']
        if amount is None or amount <= 0:
            raise forms.ValidationError('Amount must be greater than zero.')
        return amount


class DealerPortalPaymentForm(LockedPeriodMixin, forms.ModelForm):
    """Payment a dealer enters from the portal. Saved as PENDING until the
    company confirms it."""

    locked_date_field = 'payment_date'

    class Meta:

        model = DealerPayment

        fields = [
            'payment_date',
            'amount',
            'payment_mode',
            'reference_no',
            'remarks',
        ]

        widgets = {
            'payment_date': forms.DateInput(
                attrs={'type': 'date', 'class': 'form-control'}
            ),
            'amount': forms.NumberInput(
                attrs={'class': 'form-control', 'step': '0.01', 'min': '0.01'}
            ),
            'payment_mode': forms.Select(attrs={'class': 'form-select'}),
            'reference_no': forms.TextInput(attrs={'class': 'form-control'}),
            'remarks': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }

    def clean_amount(self):
        amount = self.cleaned_data['amount']
        if amount is None or amount <= 0:
            raise forms.ValidationError('Amount must be greater than zero.')
        return amount
