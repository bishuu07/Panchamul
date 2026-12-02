"""
Access-control decorators.

Every view outside the public website must use one of these:

* ``super_admin_required``          - SUPER_ADMIN only.
* ``company_required(module, action)`` - SUPER_ADMIN, or COMPANY_STAFF holding
  the given ModulePermission flag. ``module=None`` means any company user.
* ``dealer_required(module, action)`` - the dealer admin (DealerProfile),
  or dealer staff (DealerStaff) holding that DealerStaffPermission flag.
  The dealer is exposed as ``request.dealer``.
* ``dealer_admin_required``         - the dealer admin only.

All three imply ``login_required``.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .utils import has_permission, is_super_admin, portal_access


COMPANY_ROLES = ('SUPER_ADMIN', 'COMPANY_STAFF')


def super_admin_required(view_func):

    @login_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        if not is_super_admin(request.user):
            raise PermissionDenied

        return view_func(request, *args, **kwargs)

    return wrapper


def company_required(module=None, action='can_view'):

    def decorator(view_func):

        @login_required
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):

            user = request.user

            if not (
                is_super_admin(user)
                or user.role in COMPANY_ROLES
            ):
                raise PermissionDenied

            if module and not has_permission(user, module, action):
                raise PermissionDenied

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def _dealer_decorator(module, action, admin_only):

    def decorator(view_func):

        @login_required
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):

            access = portal_access(request)

            if access is None:
                raise PermissionDenied

            if access.read_only and request.method not in ('GET', 'HEAD'):
                raise PermissionDenied(
                    'The company view of a dealer portal is read-only.'
                )

            if admin_only and not access.is_admin:
                raise PermissionDenied

            if module and not access.can(module, action):
                raise PermissionDenied

            request.dealer = access.dealer
            request.dealer_profile = access.profile
            request.dealer_access = access
            request.is_dealer_admin = access.is_admin

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def dealer_required(module=None, action='can_view'):
    """Dealer portal access for the dealer admin or dealer staff.

    ``@dealer_required`` lets in any user of a dealer.
    ``@dealer_required('SALES', 'can_add')`` also needs that staff
    permission (the dealer admin has every permission).

    The company super admin can open any dealer's portal read-only from
    the company dashboard (see accounts.utils.portal_access); then only
    view permissions apply and anything but GET is refused.

    Sets ``request.dealer``, ``request.dealer_profile`` (has ``.dealer``),
    ``request.dealer_access`` and ``request.is_dealer_admin``.
    """

    if callable(module):
        return _dealer_decorator(None, 'can_view', False)(module)

    return _dealer_decorator(module, action, False)


def dealer_admin_required(view_func):
    """Dealer portal pages only the dealer admin may open (staff
    management)."""

    return _dealer_decorator(None, 'can_view', True)(view_func)
