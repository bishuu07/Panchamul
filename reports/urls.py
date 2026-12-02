from django.urls import path

from . import views

app_name = 'reports'

urlpatterns = [
    path('', views.index, name='index'),
    path('stock-summary/', views.stock_summary, name='stock_summary'),
    path('purchases/', views.purchase_report, name='purchases'),
    path('production/', views.production_report, name='production'),
    path('dispatch/', views.dispatch_report, name='dispatch'),
    path('low-stock/', views.low_stock, name='low_stock'),
    path('dealer-stock/', views.dealer_stock, name='dealer_stock'),
]
