from .utils import is_super_admin, module_permissions, portal_access, visible_notifications


def user_permissions(request):

    if not request.user.is_authenticated:
        return {'user_permissions': {}, 'is_admin': False}

    perms = module_permissions(request.user)
    is_admin = is_super_admin(request.user)

    context = {
        'user_permissions': perms,
        'is_admin': is_admin,
        'pending_dealer_payments': 0,
        'unread_notifications': 0,
    }

    if request.user.role in ('DEALER_ADMIN', 'DEALER_STAFF') or is_admin:
        access = portal_access(request)
        context['dealer_perms'] = access.flags() if access else {}
        context['is_dealer_admin'] = bool(access and access.is_admin)
        context['portal_dealer'] = access.dealer if access else None
        context['dealer_read_only'] = bool(access and access.read_only)

    if is_admin or request.user.role == 'COMPANY_STAFF':
        context['unread_notifications'] = (
            visible_notifications(request.user)
            .filter(read_at__isnull=True)
            .count()
        )

    # Company users who can review payments see how many dealer-entered
    # payments are waiting for confirmation.
    payment = perms.get('PAYMENT')
    can_review = is_admin or bool(payment and payment.can_edit)

    if can_review and request.user.role in ('SUPER_ADMIN', 'COMPANY_STAFF'):
        from dealers.models import DealerPayment
        context['pending_dealer_payments'] = (
            DealerPayment.objects.filter(status='PENDING').count()
        )

    return context
