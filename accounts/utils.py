from .models import ModulePermission


def is_super_admin(user):

    return bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.role == 'SUPER_ADMIN'
        )
    )


def module_permissions(user):
    """{module: ModulePermission} for a user, loaded once per request
    (cached on the user object, which Django creates per request)."""

    cache = getattr(user, '_module_permission_cache', None)

    if cache is None:

        cache = {}

        if user.is_authenticated:
            cache = {
                p.module: p
                for p in ModulePermission.objects.filter(user=user)
            }

        user._module_permission_cache = cache

    return cache


def has_permission(user, module, action='can_view'):

    if is_super_admin(user):
        return True

    permission = module_permissions(user).get(module)

    if not permission:
        return False

    return bool(getattr(permission, action, False))


# Role presets offered on the permission screen. Letters: V view, A add,
# E edit, D delete.
PERMISSION_PRESETS = {
    'store_keeper': (
        'Store Keeper',
        {'PRODUCT': 'VAE', 'PURCHASE': 'VAE', 'PRODUCTION': 'VA', 'STOCK': 'VA', 'REPORT': 'V'},
    ),
    'production': (
        'Production Supervisor',
        {'PRODUCT': 'V', 'PRODUCTION': 'VAE', 'STOCK': 'V', 'REPORT': 'V'},
    ),
    'dispatch': (
        'Dispatch Officer',
        {'PRODUCT': 'V', 'STOCK': 'V', 'DISPATCH': 'VAE', 'DEALER': 'V', 'REPORT': 'V'},
    ),
    'sales': (
        'Sales Officer',
        {'PRODUCT': 'V', 'DEALER': 'V', 'SALES': 'VAE', 'PAYMENT': 'VA', 'REPORT': 'V'},
    ),
    'accountant': (
        'Accountant',
        {'DEALER': 'V', 'PURCHASE': 'V', 'SALES': 'V', 'PAYMENT': 'VAE',
         'EXPENSE': 'VAED', 'REPORT': 'V'},
    ),
    'viewer': (
        'Read only (everything)',
        {code: 'V' for code, _ in ModulePermission.MODULES},
    ),
    'full': (
        'Full access',
        {code: 'VAED' for code, _ in ModulePermission.MODULES},
    ),
}


def visible_notifications(user):
    """CompanyNotification rows this company user may see."""

    from .models import CompanyNotification

    qs = CompanyNotification.objects.all()

    if is_super_admin(user):
        return qs

    if user.role != 'COMPANY_STAFF':
        return qs.none()

    modules = [
        module for module, perm in module_permissions(user).items()
        if perm.can_view
    ]

    return qs.filter(module__in=modules)


def notify_company(kind, module, title, message='', url='', dealer=None,
                   needs_attention=False):
    from .models import CompanyNotification

    return CompanyNotification.objects.create(
        kind=kind,
        module=module,
        title=title[:200],
        message=message,
        url=url,
        dealer=dealer,
        needs_attention=needs_attention,
    )



# =====================================================
# DEALER PORTAL ACCESS
# =====================================================

class DealerAccess:
    """Who a portal user is for their dealer. The dealer admin can do
    everything; staff only what their DealerStaffPermission rows allow."""

    def __init__(self, dealer, profile, is_admin, staff=None, perms=None, read_only=False):
        self.dealer = dealer
        self.profile = profile
        self.is_admin = is_admin
        self.staff = staff
        self.perms = perms or {}
        # The company super admin looking at a dealer's portal: may see
        # everything, may change nothing.
        self.read_only = read_only

    def can(self, module, action='can_view'):
        if self.read_only:
            return action == 'can_view'
        if self.is_admin:
            return True
        p = self.perms.get(module)
        return bool(p and getattr(p, action, False))

    def flags(self):
        """{module: {can_view: bool, ...}} for templates."""
        from dealers.models import DealerStaffPermission
        return {
            code: {a: self.can(code, a) for a in DealerStaffPermission.ACTIONS}
            for code, _ in DealerStaffPermission.MODULES
        }


class _ProfileStandIn:
    """Used when a dealer has staff but no admin profile yet."""

    def __init__(self, dealer):
        self.dealer = dealer
        self.admin_user = None


def dealer_access(user):
    """DealerAccess for a dealer admin or active dealer staff, else None.
    Cached on the user object (one per request)."""

    if not user.is_authenticated:
        return None

    if hasattr(user, '_dealer_access_cache'):
        return user._dealer_access_cache

    from dealers.models import DealerProfile, DealerStaff

    access = None

    profile = (
        DealerProfile.objects
        .select_related('dealer')
        .filter(admin_user=user)
        .first()
    )

    if profile is not None:
        access = DealerAccess(profile.dealer, profile, True)

    elif user.role == 'DEALER_STAFF':

        staff = (
            DealerStaff.objects
            .select_related('dealer')
            .filter(user=user, dealer__is_active=True)
            .first()
        )

        if staff is not None:
            profile = (
                DealerProfile.objects.filter(dealer=staff.dealer).first()
                or _ProfileStandIn(staff.dealer)
            )
            access = DealerAccess(
                staff.dealer,
                profile,
                False,
                staff=staff,
                perms={p.module: p for p in staff.permissions.all()},
            )

    user._dealer_access_cache = access

    return access



VIEW_DEALER_SESSION_KEY = 'company_view_dealer_id'


def portal_access(request):
    """DealerAccess for this request.

    Dealer admins and staff get their own dealer. The company super admin
    gets a read-only view of the dealer they opened from the company
    dashboard (stored in the session); otherwise None."""

    user = request.user

    if not user.is_authenticated:
        return None

    if is_super_admin(user):

        dealer_id = request.session.get(VIEW_DEALER_SESSION_KEY)

        if not dealer_id:
            return None

        from dealers.models import Dealer, DealerProfile

        dealer = Dealer.objects.filter(pk=dealer_id).first()

        if dealer is None:
            request.session.pop(VIEW_DEALER_SESSION_KEY, None)
            return None

        profile = (
            DealerProfile.objects.filter(dealer=dealer).first()
            or _ProfileStandIn(dealer)
        )

        return DealerAccess(dealer, profile, True, read_only=True)

    return dealer_access(user)
