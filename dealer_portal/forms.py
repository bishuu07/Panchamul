from django import forms
from .models import DealerCustomer,DealerSale,DealerSponsor, CompanyPayment



class DealerCustomerForm(forms.ModelForm):

    class Meta:

        model = DealerCustomer

        fields = [
            'name',
            'phone',
            'email',
            'address',
            'opening_balance',
            'is_active'
        ]


class DealerSaleForm(forms.ModelForm):

    class Meta:

        model = DealerSale

        fields = [
            'customer',
            'invoice_no',
            'sale_date',
            'paid_amount'
        ]


from .models import DealerVehicle

class DealerVehicleForm(forms.ModelForm):

    class Meta:

        model = DealerVehicle

        fields = [
            'vehicle_no',
            'driver_name',
            'phone',
            'is_active'
        ]


class DealerSponsorForm(forms.ModelForm):
    """Sponsor from the dealer's own stock. Pass ``dealer=`` so only that
    dealer's customers and stocked products can be picked."""

    class Meta:

        model = DealerSponsor

        fields = [
            'customer',
            'product',
            'quantity',
            'sponsor_date',
            'remarks'
        ]

        widgets = {
            'sponsor_date': forms.DateInput(attrs={'type': 'date'}),
            'remarks': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, dealer=None, **kwargs):

        super().__init__(*args, **kwargs)

        from inventory.models import DealerStock, Product

        customers = DealerCustomer.objects.filter(dealer=dealer, is_active=True)

        stocked = DealerStock.objects.filter(
            dealer=dealer, quantity__gt=0
        ).values('product_id')

        products = Product.objects.filter(pk__in=stocked)

        if self.instance.pk:
            products = products | Product.objects.filter(pk=self.instance.product_id)
            if self.instance.customer_id:
                customers = customers | DealerCustomer.objects.filter(
                    pk=self.instance.customer_id, dealer=dealer
                )

        self.fields['customer'].queryset = customers.distinct().order_by('name')
        self.fields['customer'].required = False
        self.fields['product'].queryset = products.distinct().order_by('name')

    def clean_quantity(self):

        qty = self.cleaned_data.get('quantity')

        if qty is not None and qty <= 0:
            raise forms.ValidationError('Quantity must be more than 0.')

        return qty


class CompanyPaymentForm(forms.ModelForm):

    class Meta:
        model = CompanyPayment
        fields = [
            'payment_date',
            'amount',
            'payment_method',
            'reference_no',
            'remarks',
        ]

        widgets = {
            'payment_date': forms.DateInput(
                attrs={
                    'type': 'date',
                    'class': 'form-control'
                }
            ),

            'amount': forms.NumberInput(
                attrs={
                    'class': 'form-control',
                    'step': '0.01',
                    'min': '0.01'
                }
            ),

            'payment_method': forms.Select(
                attrs={
                    'class': 'form-select'
                }
            ),

            'reference_no': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'e.g. PAY-0001'
                }
            ),

            'remarks': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 3,
                    'placeholder': 'Payment remarks...'
                }
            ),
        }