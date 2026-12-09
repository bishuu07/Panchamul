from django import forms
from .models import RawMaterial, Supplier, RawMaterialPurchase,MaterialIssue,Product,Production,Dispatch,MaterialReturn, SupplierPayment


class RawMaterialForm(forms.ModelForm):

    class Meta:

        model = RawMaterial

        fields = [
            'name',
            'unit',
            'minimum_stock',
            'is_active'
        ]





class SupplierForm(forms.ModelForm):

    class Meta:

        model = Supplier

        fields = [
            'name',
            'phone',
            'email',
            'address',
            'opening_balance',
            'is_active'
        ]

        labels = {
            'opening_balance': 'Opening balance payable (Rs.)',
        }

        help_texts = {
            'opening_balance': (
                'Amount already owed to this supplier before using the '
                'system. Use a negative amount for an advance paid.'
            ),
        }


class SupplierPaymentForm(forms.ModelForm):

    class Meta:

        model = SupplierPayment

        fields = [
            'supplier',
            'purchase',
            'payment_date',
            'amount',
            'payment_method',
            'reference_no',
            'remarks',
        ]

        labels = {
            'purchase': 'Against invoice (optional)',
        }

        widgets = {
            'payment_date': forms.DateInput(attrs={'type': 'date'}),
            'remarks': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['supplier'].queryset = Supplier.objects.filter(
            is_active=True
        ).order_by('name')
        self.fields['purchase'].queryset = (
            RawMaterialPurchase.objects
            .select_related('supplier')
            .order_by('-purchase_date', '-id')
        )
        self.fields['purchase'].label_from_instance = (
            lambda p: f'{p.invoice_number} - {p.supplier} ({p.purchase_date})'
        )

    def clean_amount(self):
        amount = self.cleaned_data['amount']
        if amount is None or amount <= 0:
            raise forms.ValidationError('Amount must be greater than zero.')
        return amount

    def clean(self):
        cleaned = super().clean()
        supplier = cleaned.get('supplier')
        purchase = cleaned.get('purchase')
        if supplier and purchase and purchase.supplier_id != supplier.id:
            self.add_error(
                'purchase',
                'This invoice belongs to a different supplier.'
            )
        return cleaned


class RawMaterialPurchaseForm(forms.ModelForm):

    # Optional payment made at the time of purchase. Saved as a
    # SupplierPayment linked to the purchase.
    paid_amount = forms.DecimalField(
        required=False,
        min_value=0,
        max_digits=14,
        decimal_places=2,
        label='Paid now (Rs.)',
        help_text='Leave empty or 0 if the whole purchase is on credit.'
    )

    payment_method = forms.ChoiceField(
        choices=SupplierPayment.PAYMENT_METHODS,
        required=False,
        initial='CASH',
        label='Payment method'
    )

    class Meta:

        model = RawMaterialPurchase

        fields = [
            'supplier',
            'invoice_number',
            'purchase_date',
            'manage_stock',
            'remarks'
        ]

        widgets = {
            'purchase_date': forms.DateInput(
                attrs={
                    'type': 'date'
                }
            )
        }


class MaterialIssueForm(forms.ModelForm):

    class Meta:

        model = MaterialIssue

        fields = [
            'issue_date',
            'remarks'
        ]


class ProductForm(forms.ModelForm):

    class Meta:

        model = Product

        fields = [
            'name',
            # 'sku',
            'unit',
            'minimum_stock',
            
            'is_active'
        ]

class ProductionForm(forms.ModelForm):

    class Meta:

        model = Production

        fields = [
            'batch_number',
            'production_date',
            'remarks'
        ]

        widgets = {
            'production_date': forms.DateInput(
                attrs={'type': 'date'}
            )
        }


class DispatchForm(forms.ModelForm):

    class Meta:

        model = Dispatch

        fields = [
            'dealer',
            'dispatch_no',
            'dispatch_date',
            'remarks'
        ]

        widgets = {
            'dispatch_date': forms.DateInput(
                attrs={
                    'type': 'date'
                }
            )
        }



class MaterialReturnForm(forms.ModelForm):

    class Meta:

        model = MaterialReturn

        fields = [
            "return_date",
            "remarks",
        ]

        widgets = {

            "return_date": forms.DateInput(
                attrs={"type": "date"}
            ),

            "remarks": forms.Textarea(
                attrs={"rows": 3}
            ),

        }

# =====================================================
# Closed fiscal years are read-only
# =====================================================

from fiscal.services import assert_date_open  # noqa: E402

_DATE_FIELDS = {
    RawMaterialPurchaseForm: 'purchase_date',
    MaterialIssueForm: 'issue_date',
    ProductionForm: 'production_date',
    DispatchForm: 'dispatch_date',
    MaterialReturnForm: 'return_date',
}


def _open_period_clean(field_name):

    def clean(self):
        value = self.cleaned_data.get(field_name)
        assert_date_open(value)
        return value

    return clean


for _form, _field in _DATE_FIELDS.items():
    setattr(_form, f'clean_{_field}', _open_period_clean(_field))
    _form.base_fields[_field].widget = forms.DateInput(attrs={'type': 'date'})


class StockAdjustmentForm(forms.Form):

    item = forms.ChoiceField(label='Item')

    adjustment_date = forms.DateField(
        widget=forms.DateInput(attrs={'type': 'date'})
    )

    counted_qty = forms.DecimalField(
        label='Counted quantity (physical stock)',
        max_digits=14,
        decimal_places=2,
        min_value=0
    )

    reason = forms.ChoiceField(choices=())

    remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'rows': 2})
    )

    def __init__(self, *args, **kwargs):

        from .models import StockAdjustment

        super().__init__(*args, **kwargs)

        self.fields['reason'].choices = StockAdjustment.REASONS

        self.fields['item'].choices = [('', 'Select item')] + [
            ('Raw materials', [
                (f'MATERIAL:{m.pk}', f'{m.name} (stock {m.current_stock} {m.unit})')
                for m in RawMaterial.objects.filter(is_active=True).order_by('name')
            ]),
            ('Finished products', [
                (f'PRODUCT:{p.pk}', f'{p.name} (stock {p.current_stock} {p.unit})')
                for p in Product.objects.filter(is_active=True).order_by('name')
            ]),
        ]

    def clean_adjustment_date(self):
        value = self.cleaned_data.get('adjustment_date')
        assert_date_open(value)
        return value

    def clean_item(self):

        value = self.cleaned_data['item']

        try:
            kind, pk = value.split(':')
        except ValueError:
            raise forms.ValidationError('Select an item.')

        model = RawMaterial if kind == 'MATERIAL' else Product
        obj = model.objects.filter(pk=pk).first()

        if kind not in ('MATERIAL', 'PRODUCT') or obj is None:
            raise forms.ValidationError('Select an item.')

        return kind, obj



class StockAdjustmentEditForm(forms.Form):
    """Correct a saved adjustment. The item stays the same; to adjust a
    different item, delete this one and add a new one."""

    adjustment_date = forms.DateField(
        widget=forms.DateInput(attrs={'type': 'date'})
    )

    counted_qty = forms.DecimalField(
        label='Counted quantity (physical stock)',
        max_digits=14,
        decimal_places=2,
        min_value=0
    )

    reason = forms.ChoiceField(choices=())

    remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'rows': 2})
    )

    def __init__(self, *args, adjustment=None, **kwargs):

        from .models import StockAdjustment

        super().__init__(*args, **kwargs)

        self.adjustment = adjustment
        self.fields['reason'].choices = StockAdjustment.REASONS

    def clean_adjustment_date(self):
        value = self.cleaned_data.get('adjustment_date')
        assert_date_open(value)
        return value

    def clean(self):

        data = super().clean()

        from fiscal.services import closed_year_for

        fy = closed_year_for(self.adjustment.adjustment_date)

        if fy:
            raise forms.ValidationError(
                f'This adjustment is in closed FY {fy.name} and can no longer be changed.'
            )

        counted = data.get('counted_qty')

        if counted is not None and counted == self.adjustment.system_qty:
            self.add_error(
                'counted_qty',
                'Counted quantity equals the system quantity at that time, so '
                'there is nothing to adjust. Delete the adjustment instead.'
            )

        return data



class PurchaseEditForm(RawMaterialPurchaseForm):
    """Edit a purchase header. Payments are managed on the supplier
    payment pages, so the 'paid now' fields are not shown."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        del self.fields['paid_amount']
        del self.fields['payment_method']

    def clean(self):

        data = super().clean()

        from fiscal.services import closed_year_for

        if self.instance.pk:
            original = (
                type(self.instance).objects
                .filter(pk=self.instance.pk)
                .values_list('purchase_date', flat=True)
                .first()
            )
            fy = closed_year_for(original)
            if fy:
                raise forms.ValidationError(
                    f'This purchase is dated {original}, in closed FY {fy.name}, '
                    f'so it can no longer be changed.'
                )

        return data
