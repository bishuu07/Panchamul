from django.urls import path

from . import views

app_name = "branding"

urlpatterns = [
    # public website
    path("custom-branding/", views.apply, name="apply"),
    path("custom-branding/submitted/", views.apply_done, name="apply_done"),

    # ERP
    path("dashboard/branding/requests/", views.request_list, name="request_list"),
    path("dashboard/branding/requests/<int:pk>/", views.request_detail, name="request_detail"),
    path("dashboard/branding/prices/", views.option_list, name="option_list"),
    path("dashboard/branding/prices/add/", views.option_form, name="option_add"),
    path("dashboard/branding/prices/<int:pk>/edit/", views.option_form, name="option_edit"),
    path("dashboard/branding/prices/<int:pk>/toggle/", views.option_toggle, name="option_toggle"),
    path("dashboard/branding/partners/", views.partner_list, name="partner_list"),
    path("dashboard/branding/partners/add/", views.partner_form, name="partner_add"),
    path("dashboard/branding/partners/<int:pk>/edit/", views.partner_form, name="partner_edit"),
    path("dashboard/branding/partners/<int:pk>/toggle/", views.partner_toggle, name="partner_toggle"),
    path("dashboard/branding/partners/<int:pk>/delete/", views.partner_delete, name="partner_delete"),
]
