from django import forms
from .models import User
from dealers.models import Dealer


class StaffCreateForm(forms.ModelForm):

    password = forms.CharField(
        widget=forms.PasswordInput()
    )

    class Meta:
        model = User

        fields = [
            'first_name',
            'last_name',
            'username',
            'email',
            'phone',
            'password'
        ]

class DealerAdminCreateForm(forms.ModelForm):

    password = forms.CharField(
        widget=forms.PasswordInput()
    )

    dealer = forms.ModelChoiceField(
        queryset=Dealer.objects.none(),
        help_text='Only active dealers without an admin are listed.'
    )

    class Meta:

        model = User

        fields = [
            'username',
            'first_name',
            'last_name',
            'email',
            'phone',
            'password'
        ]

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        from dealers.models import DealerProfile

        # A dealer has one admin (DealerProfile is one-to-one).
        self.fields['dealer'].queryset = (
            Dealer.objects
            .filter(is_active=True)
            .exclude(pk__in=DealerProfile.objects.values('dealer_id'))
            .order_by('name')
        )

from django.contrib.auth.password_validation import validate_password  # noqa: E402


class UserEditForm(forms.ModelForm):
    """Edit a staff or dealer admin login. Password is optional."""

    password = forms.CharField(
        widget=forms.PasswordInput(render_value=False),
        required=False,
        help_text='Leave empty to keep the current password.'
    )

    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'username', 'email', 'phone', 'is_active']
        labels = {'is_active': 'Can log in'}

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            validate_password(password, self.instance)
        return password

    def save(self, commit=True):
        user = super().save(commit=False)
        if self.cleaned_data.get('password'):
            user.set_password(self.cleaned_data['password'])
        if commit:
            user.save()
        return user


class DealerAdminEditForm(UserEditForm):

    dealer = forms.ModelChoiceField(queryset=Dealer.objects.none())

    def __init__(self, *args, current_dealer=None, **kwargs):

        super().__init__(*args, **kwargs)

        from dealers.models import DealerProfile

        taken = DealerProfile.objects.exclude(dealer=current_dealer).values('dealer_id')

        self.fields['dealer'].queryset = (
            Dealer.objects.exclude(pk__in=taken).order_by('name')
        )
        self.fields['dealer'].initial = current_dealer
        self.fields['dealer'].help_text = 'Only dealers without another admin are listed.'
