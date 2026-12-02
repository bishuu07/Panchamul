from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy
from . import views

from .views import (
    PasswordChangeDoneView,
    PasswordChangeView,
    dealer_admin_create,
    dealer_admin_list,
    permission_assign,
    permission_edit,
    staff_toggle_active,
    permission_list,
    staff_create,
    staff_list,
    user_login,
    user_logout,
)

urlpatterns = [
    path('login/', user_login, name='login'),

    path('staff/', staff_list, name='staff_list'),
    path('staff/create/', staff_create, name='staff_create'),
    path('logout/', user_logout, name='logout'),

    path('dealer-admins/', dealer_admin_list, name='dealer_admin_list'),
    path('dealer-admins/create/', dealer_admin_create, name='dealer_admin_create'),

    path('permissions/', permission_list, name='permission_list'),
    path('permissions/assign/', permission_assign, name='permission_assign'),
    path('permissions/user/<int:user_id>/', permission_edit, name='permission_edit'),
    path('staff/<int:user_id>/toggle-active/', staff_toggle_active, name='staff_toggle_active'),

    # Change password (logged-in users)
    path(
        'password/change/',
        PasswordChangeView.as_view(),
        name='password_change',
    ),
    path(
        'password/change/done/',
        PasswordChangeDoneView.as_view(),
        name='password_change_done',
    ),

    # Forgot password (reset link sent by email)
    path(
        'password-reset/',
        auth_views.PasswordResetView.as_view(
            template_name='accounts/password_reset_form.html',
            email_template_name='accounts/password_reset_email.html',
            subject_template_name='accounts/password_reset_subject.txt',
            success_url=reverse_lazy('password_reset_done'),
        ),
        name='password_reset',
    ),
    path(
        'password-reset/done/',
        auth_views.PasswordResetDoneView.as_view(
            template_name='accounts/password_reset_done.html',
        ),
        name='password_reset_done',
    ),
    path(
        'reset/<uidb64>/<token>/',
        auth_views.PasswordResetConfirmView.as_view(
            template_name='accounts/password_reset_confirm.html',
            success_url=reverse_lazy('password_reset_complete'),
        ),
        name='password_reset_confirm',
    ),
    path(
        'reset/done/',
        auth_views.PasswordResetCompleteView.as_view(
            template_name='accounts/password_reset_complete.html',
        ),
        name='password_reset_complete',
    ),

    path('notifications/', views.notification_list, name='notification_list'),
    path('notifications/<int:pk>/open/', views.notification_open, name='notification_open'),
    path('notifications/read-all/', views.notification_read_all, name='notification_read_all'),

    path('staff/<int:user_id>/edit/', views.staff_edit, name='staff_edit'),
    path('staff/<int:user_id>/delete/', views.staff_delete, name='staff_delete'),
    path('dealer-admins/<int:user_id>/edit/', views.dealer_admin_edit, name='dealer_admin_edit'),
    path('dealer-admins/<int:user_id>/toggle/', views.dealer_admin_toggle, name='dealer_admin_toggle'),
    path('dealer-admins/<int:user_id>/delete/', views.dealer_admin_delete, name='dealer_admin_delete'),
]
