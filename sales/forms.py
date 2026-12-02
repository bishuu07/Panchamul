from django import forms

from fiscal.forms import LockedPeriodMixin
from .models import Customer,CustomerPayment, SalesReturn 


class CustomerForm(forms.ModelForm):

    class Meta:

        model = Customer

        fields = [
            'name',
            'phone',
            'email',
            'address',
            'opening_balance',
            'is_active'
        ]

from .models import Sale


class SaleForm(LockedPeriodMixin, forms.ModelForm):

    locked_date_field = 'sale_date'

    class Meta:

        model = Sale

        fields = [
            'customer',
            'invoice_no',
            'sale_date',
            'paid_amount'
        ]


class CustomerPaymentForm(LockedPeriodMixin, forms.ModelForm):

    locked_date_field = 'payment_date'

    class Meta:

        model = CustomerPayment

        fields = [
            'customer',
            'payment_date',
            'amount',
            'remarks'
        ]


class SalesReturnForm(LockedPeriodMixin, forms.ModelForm):

    locked_date_field = 'return_date'

    class Meta:

        model = SalesReturn

        fields = [
            'return_no',
            'sale',
            'return_date',
            'remarks'
        ]

    sale = forms.ModelChoiceField(
        queryset=Sale.objects.all().order_by(
            '-id'
        )
    )

from .models import CompanySponsor  # noqa: E402
from inventory.models import Product as _Product  # noqa: E402


class CompanySponsorForm(LockedPeriodMixin, forms.ModelForm):

    locked_date_field = 'sponsor_date'

    class Meta:

        model = CompanySponsor

        fields = [
            'sponsor_date',
            'product',
            'quantity',
            'customer',
            'recipient',
            'purpose',
        ]

        widgets = {
            'sponsor_date': forms.DateInput(attrs={'type': 'date'}),
        }

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        products = _Product.objects.filter(is_active=True)
        customers = Customer.objects.filter(is_active=True)

        # Keep the current choice selectable even if it was deactivated.
        if self.instance.pk:
            products = products | _Product.objects.filter(pk=self.instance.product_id)
            if self.instance.customer_id:
                customers = customers | Customer.objects.filter(pk=self.instance.customer_id)

        self.fields['product'].queryset = products.distinct().order_by('name')
        self.fields['product'].label_from_instance = (
            lambda p: f'{p.name} (stock {p.current_stock} {p.unit})'
        )
        self.fields['customer'].queryset = customers.distinct().order_by('name')
        self.fields['customer'].required = False

        for name, field in self.fields.items():
            css = 'form-select' if name in ('product', 'customer') else 'form-control'
            field.widget.attrs.setdefault('class', css)

    def clean_quantity(self):

        qty = self.cleaned_data.get('quantity')

        if qty is not None and qty <= 0:
            raise forms.ValidationError('Quantity must be more than 0.')

        return qty

    def clean(self):

        data = super().clean()

        if not data.get('customer') and not (data.get('recipient') or '').strip():
            self.add_error(
                'recipient',
                'Pick a customer or type who received the sponsor.'
            )

        return data



class SaleEditForm(LockedPeriodMixin, forms.ModelForm):
    """Invoice number, date and amount paid at the time of sale. Items and
    customer are fixed; to change them delete the sale and enter it again."""

    locked_date_field = 'sale_date'

    class Meta:
        model = Sale
        fields = ['invoice_no', 'sale_date', 'paid_amount']
        widgets = {'sale_date': forms.DateInput(attrs={'type': 'date'})}

    def clean_paid_amount(self):

        paid = self.cleaned_data.get('paid_amount')

        if paid is not None and paid < 0:
            raise forms.ValidationError('Paid amount cannot be negative.')

        if paid is not None and paid > self.instance.total_amount:
            raise forms.ValidationError(
                f'Paid amount cannot be more than the invoice total '
                f'(Rs. {self.instance.total_amount}).'
            )

        return paid
