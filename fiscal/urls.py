from django.urls import path

from . import views

app_name = 'fiscal'

urlpatterns = [
    path('select/', views.select_year, name='select_year'),
    path('years/', views.year_list, name='year_list'),
    path('years/<int:pk>/edit/', views.year_edit, name='year_edit'),
    path('years/<int:pk>/close/', views.year_close, name='year_close'),
    path('years/<int:pk>/reopen/', views.year_reopen, name='year_reopen'),
    path('years/<int:pk>/closing-stock/', views.closing_stock, name='closing_stock'),
    path('backups/', views.backup_list, name='backup_list'),
    path('backups/create/', views.backup_create, name='backup_create'),
    path('backups/<int:pk>/download/', views.backup_download, name='backup_download'),
]
