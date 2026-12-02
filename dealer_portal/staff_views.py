"""Dealer staff: the dealer admin creates logins for their own people and
chooses what each one may see and do in the portal."""

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.decorators import dealer_admin_required
from dealers.models import DealerStaff, DealerStaffPermission


User = get_user_model()

ACTION_LABELS = [
    ('can_view', 'View'),
    ('can_add', 'Add'),
    ('can_edit', 'Edit'),
    ('can_delete', 'Delete'),
]


class DealerStaffForm(forms.ModelForm):

    designation = forms.CharField(
        max_length=100,
        required=False,
        help_text='e.g. Counter, Driver, Accountant'
    )

    password = forms.CharField(
        widget=forms.PasswordInput(render_value=False),
        required=False,
    )

    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'username', 'email', 'phone']

    def __init__(self, *args, creating=True, **kwargs):

        super().__init__(*args, **kwargs)

        self.creating = creating
        self.fields['password'].required = creating
        self.fields['password'].help_text = (
            'At least 8 characters.' if creating
            else 'Leave empty to keep the current password.'
        )

        for field in self.fields.values():
            field.widget.attrs.setdefault('class', 'form-control')

    def clean_password(self):

        password = self.cleaned_data.get('password')

        if password:
            validate_password(password, self.instance if self.instance.pk else None)

        return password


def _permission_rows(staff, post=None):

    existing = {}

    if staff is not None:
        existing = {p.module: p for p in staff.permissions.all()}

    rows = []

    for code, label in DealerStaffPermission.MODULES:

        if post is not None:
            flags = [bool(post.get(f'{code}__{a}')) for a, _ in ACTION_LABELS]
        else:
            p = existing.get(code)
            flags = [bool(p and getattr(p, a)) for a, _ in ACTION_LABELS]

        rows.append({
            'code': code,
            'label': label,
            'flags': list(zip([a for a, _ in ACTION_LABELS], flags)),
        })

    return rows


def _save_permissions(staff, post):

    for code, _ in DealerStaffPermission.MODULES:

        flags = [bool(post.get(f'{code}__{a}')) for a, _ in ACTION_LABELS]

        if any(flags[1:]):
            flags[0] = True

        if any(flags):
            DealerStaffPermission.objects.update_or_create(
                staff=staff,
                module=code,
                defaults=dict(zip([a for a, _ in ACTION_LABELS], flags)),
            )
        else:
            DealerStaffPermission.objects.filter(staff=staff, module=code).delete()


def _get_staff(request, pk):

    return get_object_or_404(
        DealerStaff.objects.select_related('user'),
        pk=pk,
        dealer=request.dealer,
    )


@dealer_admin_required
def dealer_staff_list(request):

    staff = (
        DealerStaff.objects
        .filter(dealer=request.dealer)
        .select_related('user')
        .prefetch_related('permissions')
    )

    modules = dict(DealerStaffPermission.MODULES)

    for s in staff:
        s.access_summary = [
            (modules[p.module], ''.join(
                letter for letter, a in zip('VAED', DealerStaffPermission.ACTIONS)
                if getattr(p, a)
            ))
            for p in s.permissions.all()
        ]

    return render(request, 'dealer_portal/staff_list.html', {'staff': staff})


@dealer_admin_required
def dealer_staff_create(request):

    form = DealerStaffForm(request.POST or None, creating=True)

    if request.method == 'POST' and form.is_valid():

        with transaction.atomic():

            user = form.save(commit=False)
            user.role = 'DEALER_STAFF'
            user.set_password(form.cleaned_data['password'])
            user.save()

            staff = DealerStaff.objects.create(
                user=user,
                dealer=request.dealer,
                designation=form.cleaned_data['designation'],
                created_by=request.user,
            )

            _save_permissions(staff, request.POST)

        messages.success(request, f'Staff {user.username} created. They can log in now.')

        return redirect('dealer_staff_list')

    return render(request, 'dealer_portal/staff_form.html', {
        'form': form,
        'title': 'Add Staff',
        'rows': _permission_rows(None, request.POST if request.method == 'POST' else None),
        'actions': ACTION_LABELS,
    })


@dealer_admin_required
def dealer_staff_edit(request, pk):

    staff = _get_staff(request, pk)
    user = staff.user

    form = DealerStaffForm(
        request.POST or None,
        instance=user,
        creating=False,
        initial={'designation': staff.designation},
    )

    if request.method == 'POST' and form.is_valid():

        with transaction.atomic():

            user = form.save(commit=False)

            if form.cleaned_data.get('password'):
                user.set_password(form.cleaned_data['password'])

            user.save()

            staff.designation = form.cleaned_data['designation']
            staff.save(update_fields=['designation'])

            _save_permissions(staff, request.POST)

        messages.success(request, f'Staff {user.username} saved.')

        return redirect('dealer_staff_list')

    return render(request, 'dealer_portal/staff_form.html', {
        'form': form,
        'title': f'Edit Staff: {user.username}',
        'staff': staff,
        'rows': _permission_rows(staff, request.POST if request.method == 'POST' else None),
        'actions': ACTION_LABELS,
    })


@require_POST
@dealer_admin_required
def dealer_staff_toggle(request, pk):

    staff = _get_staff(request, pk)
    user = staff.user

    user.is_active = not user.is_active
    user.save(update_fields=['is_active'])

    messages.success(
        request,
        f'{user.username} can {"now" if user.is_active else "no longer"} log in.'
    )

    return redirect('dealer_staff_list')


@require_POST
@dealer_admin_required
def dealer_staff_delete(request, pk):

    staff = _get_staff(request, pk)
    user = staff.user
    username = user.username

    try:
        with transaction.atomic():
            user.delete()
    except ProtectedError:
        user.is_active = False
        user.save(update_fields=['is_active'])
        messages.warning(
            request,
            f'{username} has records that must be kept, so the login was '
            f'disabled instead of deleted.'
        )
    else:
        messages.success(request, f'Staff {username} deleted.')

    return redirect('dealer_staff_list')
