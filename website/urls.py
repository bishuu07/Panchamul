from django.urls import path

from . import views

app_name = "website"

urlpatterns = [
    path("", views.home, name="home"),
    path("about-us/", views.about, name="about"),
    path("our-services/", views.services, name="services"),
    path("contact/", views.contact, name="contact"),

    # ERP (super admin)
    path("dashboard/website/inquiries/", views.inquiry_list, name="inquiry_list"),
    path("dashboard/website/inquiries/<int:pk>/toggle-read/", views.inquiry_toggle_read, name="inquiry_toggle_read"),
    path("dashboard/website/inquiries/<int:pk>/delete/", views.inquiry_delete, name="inquiry_delete"),
]
