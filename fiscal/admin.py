from django.contrib import admin

from .models import BackupRecord, ClosingStock, FiscalYear


@admin.register(FiscalYear)
class FiscalYearAdmin(admin.ModelAdmin):
    list_display = ('name', 'start_date', 'end_date', 'is_current', 'status')


@admin.register(ClosingStock)
class ClosingStockAdmin(admin.ModelAdmin):
    list_display = ('fiscal_year', 'item_type', 'dealer_name', 'item_name', 'quantity')
    list_filter = ('fiscal_year', 'item_type')


@admin.register(BackupRecord)
class BackupRecordAdmin(admin.ModelAdmin):
    list_display = ('file_name', 'kind', 'fiscal_year', 'size', 'created_at')
