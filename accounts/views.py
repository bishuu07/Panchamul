from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth import views as auth_views
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from dealers.models import DealerProfile

from .decorators import company_required, super_admin_required
from .forms import DealerAdminCreateForm, DealerAdminEditForm, StaffCreateForm, UserEditForm
from .models import ModulePermission, PermissionLog, User
from .utils import PERMISSION_PRESETS, is_super_admin, visible_notifications


ROLE_DASHBOARDS = {
    'SUPER_ADMIN': 'super_dashboard',
    'COMPANY_STAFF': 'staff_dashboard',
    'DEALER_ADMIN': 'dealer_dashboard',
    'DEALER_STAFF': 'dealer_staff_dashboard',
}


def _dashboard_for(user):

    if is_super_admin(user):
        return 'super_dashboard'

    return ROLE_DASHBOARDS.get(user.role)


@require_http_methods(['GET', 'POST'])
def user_login(request):

    if request.user.is_authenticated:

        dashboard = _dashboard_for(request.user)

        if dashboard:
            return redirect(dashboard)

    if request.method == 'POST':

        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')

        if not username or not password:
            return render(request, 'accounts/login.html', {
                'error': 'Please enter both username and password.',
                'username': username,
            })

        user = authenticate(
            request,
            username=username,
            password=password
        )

        if user is None:
            return render(request, 'accounts/login.html', {
                'error': 'Invalid username or password.',
                'username': username,
            })

        dashboard = _dashboard_for(user)

        if dashboard is None:
            return render(request, 'accounts/login.html', {
                'error': (
                    'Your account does not have a valid role. '
                    'Please contact the administrator.'
                ),
                'username': username,
            })

        login(request, user)

        next_url = request.POST.get('next') or request.GET.get('next')

        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)

        return redirect(dashboard)

    return render(
        request,
        'accounts/login.html'
    )


def _base_template_for(user):

    if user.role in ('DEALER_ADMIN', 'DEALER_STAFF'):
        return 'dashboard/dealer_base.html'

    return 'dashboard/base.html'


class _DashboardContextMixin:
    """Render inside the dashboard layout that matches the user's role."""

    def get_context_data(self, **kwargs):

        context = super().get_context_data(**kwargs)

        context['base_template'] = _base_template_for(self.request.user)
        context['dashboard_url'] = _dashboard_for(self.request.user)

        return context


class PasswordChangeView(_DashboardContextMixin, auth_views.PasswordChangeView):
    """Requires login; keeps the user signed in after the change."""

    template_name = 'accounts/password_change_form.html'
    success_url = reverse_lazy('password_change_done')


class PasswordChangeDoneView(_DashboardContextMixin, auth_views.PasswordChangeDoneView):

    template_name = 'accounts/password_change_done.html'


def user_logout(request):

    logout(request)

    messages.success(request, 'You have successfully logged out.')

    return redirect('website:home')


@super_admin_required
def staff_list(request):

    staffs = User.objects.filter(
        role='COMPANY_STAFF'
    ).order_by('username')

    return render(
        request,
        'dashboard/super_admin/staff_list.html',
        {
            'staffs': staffs
        }
    )


@super_admin_required
def staff_create(request):

    form = StaffCreateForm(
        request.POST or None
    )

    if form.is_valid():

        user = form.save(
            commit=False
        )

        user.role = 'COMPANY_STAFF'

        user.set_password(
            form.cleaned_data['password']
        )

        user.save()

        messages.success(
            request,
            f'Staff {user.username} created. Set their permissions next.'
        )

        return redirect('permission_edit', user_id=user.pk)

    return render(
        request,
        'dashboard/super_admin/staff_create.html',
        {
            'form': form
        }
    )


@super_admin_required
def dealer_admin_create(request):

    form = DealerAdminCreateForm(
        request.POST or None
    )

    if form.is_valid():

        dealer = form.cleaned_data['dealer']

        user = form.save(
            commit=False
        )

        user.role = 'DEALER_ADMIN'

        user.set_password(
            form.cleaned_data['password']
        )

        user.save()

        DealerProfile.objects.create(
            dealer=dealer,
            admin_user=user
        )

        return redirect(
            'dealer_admin_list'
        )

    return render(
        request,
        'dashboard/super_admin/dealer_admin_create.html',
        {
            'form': form
        }
    )


@super_admin_required
def dealer_admin_list(request):

    dealer_admins = list(
        User.objects.filter(role='DEALER_ADMIN').order_by('username')
    )

    dealers = {
        p.admin_user_id: p.dealer
        for p in DealerProfile.objects.select_related('dealer')
    }

    for admin in dealer_admins:
        admin.dealer = dealers.get(admin.pk)

    return render(
        request,
        'dashboard/super_admin/dealer_admin_list.html',
        {
            'dealer_admins': dealer_admins
        }
    )


@super_admin_required
def permission_assign(request):
    """Pick a staff member, then edit their permissions."""

    user_id = request.GET.get('user') or request.POST.get('user')

    if user_id and str(user_id).isdigit():
        return redirect('permission_edit', user_id=user_id)

    return redirect('permission_list')


def _company_staff():

    return User.objects.filter(role='COMPANY_STAFF').order_by('username')


def _permission_rows(user):

    existing = {p.module: p for p in ModulePermission.objects.filter(user=user)}

    rows = []

    for code, label in ModulePermission.MODULES:
        p = existing.get(code)
        rows.append({
            'code': code,
            'label': label,
            'flags': [
                (action, bool(p and getattr(p, action)))
                for action in ModulePermission.ACTIONS
            ],
        })

    return rows


def _flags_text(flags):

    text = ''.join(
        letter for letter, on in zip('VAED', flags) if on
    )

    return text or 'none'


@super_admin_required
def permission_edit(request, user_id):

    staff = get_object_or_404(User, pk=user_id, role='COMPANY_STAFF')

    if request.method == 'POST':

        before = {
            p.module: tuple(getattr(p, a) for a in ModulePermission.ACTIONS)
            for p in ModulePermission.objects.filter(user=staff)
        }

        changes = []

        with transaction.atomic():

            for code, label in ModulePermission.MODULES:

                flags = [
                    bool(request.POST.get(f'{code}__{action}'))
                    for action in ModulePermission.ACTIONS
                ]

                # Add / edit / delete need view.
                if any(flags[1:]):
                    flags[0] = True

                old = before.get(code, (False,) * 4)

                if tuple(flags) == tuple(old):
                    continue

                changes.append(
                    f'{label}: {_flags_text(old)} -> {_flags_text(flags)}'
                )

                if any(flags):
                    ModulePermission.objects.update_or_create(
                        user=staff,
                        module=code,
                        defaults=dict(zip(ModulePermission.ACTIONS, flags)),
                    )
                else:
                    ModulePermission.objects.filter(user=staff, module=code).delete()

            if changes:
                PermissionLog.objects.create(
                    user=staff,
                    changed_by=request.user,
                    summary='\n'.join(changes),
                )

        if changes:
            messages.success(request, f'Permissions for {staff.username} saved ({len(changes)} module(s) changed).')
        else:
            messages.info(request, 'No changes to save.')

        return redirect('permission_edit', user_id=staff.pk)

    copy_from = request.GET.get('copy_from')
    source = None

    if copy_from and copy_from.isdigit():
        source = User.objects.filter(pk=copy_from, role='COMPANY_STAFF').first()

    return render(request, 'dashboard/super_admin/permission_edit.html', {
        'staff': staff,
        'rows': _permission_rows(source or staff),
        'copied_from': source,
        'others': _company_staff().exclude(pk=staff.pk),
        'actions': [('can_view', 'View'), ('can_add', 'Add'), ('can_edit', 'Edit'), ('can_delete', 'Delete')],
        'presets': PERMISSION_PRESETS,
        'presets_json': {key: perms for key, (label, perms) in PERMISSION_PRESETS.items()},
        'logs': staff.permission_logs.select_related('changed_by')[:15],
    })


@super_admin_required
def permission_list(request):

    staff = list(_company_staff())

    perms = {}
    for p in ModulePermission.objects.filter(user__in=staff):
        perms[(p.user_id, p.module)] = p

    rows = []

    for user in staff:
        cells = []
        for code, _ in ModulePermission.MODULES:
            p = perms.get((user.pk, code))
            cells.append(
                ''.join(
                    letter for letter, action in zip('VAED', ModulePermission.ACTIONS)
                    if p and getattr(p, action)
                )
            )
        rows.append({'user': user, 'cells': cells})

    return render(request, 'dashboard/super_admin/permission_list.html', {
        'rows': rows,
        'modules': ModulePermission.MODULES,
        'logs': PermissionLog.objects.select_related('user', 'changed_by')[:20],
    })


@require_POST
@super_admin_required
def staff_toggle_active(request, user_id):

    staff = get_object_or_404(User, pk=user_id, role='COMPANY_STAFF')

    staff.is_active = not staff.is_active
    staff.save(update_fields=['is_active'])

    PermissionLog.objects.create(
        user=staff,
        changed_by=request.user,
        summary='Login enabled' if staff.is_active else 'Login disabled',
    )

    messages.success(
        request,
        f'{staff.username} can {"now" if staff.is_active else "no longer"} log in.'
    )

    return redirect(request.POST.get('next') or 'permission_list')


# =====================================================
# COMPANY NOTIFICATIONS
# =====================================================

@company_required()
def notification_list(request):

    show = request.GET.get('show', 'unread')

    notifications = visible_notifications(request.user).select_related(
        'dealer', 'read_by'
    )

    if show == 'unread':
        notifications = notifications.filter(read_at__isnull=True)

    paginator = Paginator(notifications, 25)

    return render(request, 'accounts/notification_list.html', {
        'page': paginator.get_page(request.GET.get('page')),
        'show': show,
    })


@require_POST
@company_required()
def notification_open(request, pk):
    """Mark a notification read and go to what it is about."""

    notification = get_object_or_404(
        visible_notifications(request.user), pk=pk
    )

    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.read_by = request.user
        notification.save(update_fields=['read_at', 'read_by'])

    if request.POST.get('stay'):
        return redirect('notification_list')

    target = notification.url

    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}
    ):
        return redirect(target)

    return redirect('notification_list')


@require_POST
@company_required()
def notification_read_all(request):

    visible_notifications(request.user).filter(
        read_at__isnull=True
    ).update(read_at=timezone.now(), read_by=request.user)

    messages.success(request, 'All notifications marked as read.')

    return redirect('notification_list')



# =====================================================
# EDIT / DELETE STAFF AND DEALER ADMINS
# =====================================================

def _delete_user(request, user, label):
    """Delete a login. Records the user entered keep their data (their
    created_by becomes empty); if something protects the user, the login
    is disabled instead."""

    username = user.username

    try:
        with transaction.atomic():
            user.delete()
    except ProtectedError:
        user.is_active = False
        user.save(update_fields=['is_active'])
        messages.warning(
            request,
            f'{label} {username} has records that must be kept, so the '
            f'login was disabled instead.'
        )
    else:
        messages.success(request, f'{label} {username} deleted.')


@super_admin_required
def staff_edit(request, user_id):

    staff = get_object_or_404(User, pk=user_id, role='COMPANY_STAFF')

    form = UserEditForm(request.POST or None, instance=staff)

    if request.method == 'POST' and form.is_valid():

        form.save()

        PermissionLog.objects.create(
            user=staff,
            changed_by=request.user,
            summary='Details edited'
            + (' (password changed)' if form.cleaned_data.get('password') else ''),
        )

        messages.success(request, f'Staff {staff.username} saved.')

        return redirect('staff_list')

    return render(request, 'dashboard/super_admin/user_edit.html', {
        'form': form,
        'title': f'Edit Staff: {staff.username}',
        'back_url': 'staff_list',
    })


@require_POST
@super_admin_required
def staff_delete(request, user_id):

    staff = get_object_or_404(User, pk=user_id, role='COMPANY_STAFF')

    _delete_user(request, staff, 'Staff')

    return redirect('staff_list')


@super_admin_required
def dealer_admin_edit(request, user_id):

    admin = get_object_or_404(User, pk=user_id, role='DEALER_ADMIN')

    profile = DealerProfile.objects.select_related('dealer').filter(admin_user=admin).first()

    form = DealerAdminEditForm(
        request.POST or None,
        instance=admin,
        current_dealer=profile.dealer if profile else None,
    )

    if request.method == 'POST' and form.is_valid():

        with transaction.atomic():

            form.save()

            dealer = form.cleaned_data['dealer']

            if profile is None:
                DealerProfile.objects.create(dealer=dealer, admin_user=admin)
            elif profile.dealer_id != dealer.pk:
                profile.dealer = dealer
                profile.save(update_fields=['dealer'])

        messages.success(request, f'Dealer admin {admin.username} saved.')

        return redirect('dealer_admin_list')

    return render(request, 'dashboard/super_admin/user_edit.html', {
        'form': form,
        'title': f'Edit Dealer Admin: {admin.username}',
        'back_url': 'dealer_admin_list',
    })


@require_POST
@super_admin_required
def dealer_admin_toggle(request, user_id):

    admin = get_object_or_404(User, pk=user_id, role='DEALER_ADMIN')

    admin.is_active = not admin.is_active
    admin.save(update_fields=['is_active'])

    messages.success(
        request,
        f'{admin.username} can {"now" if admin.is_active else "no longer"} log in.'
    )

    return redirect('dealer_admin_list')


@require_POST
@super_admin_required
def dealer_admin_delete(request, user_id):
    """Removes the login only. The dealer, its stock, ledger and staff
    stay; a new admin can be created for the dealer afterwards."""

    admin = get_object_or_404(User, pk=user_id, role='DEALER_ADMIN')

    _delete_user(request, admin, 'Dealer admin')

    return redirect('dealer_admin_list')
