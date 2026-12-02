from django.contrib import admin

from .models import BrandingOption, BrandingPartner, BrandingRequest


@admin.register(BrandingOption)
class BrandingOptionAdmin(admin.ModelAdmin):
    list_display = ("name", "pricing_unit", "price", "pieces_per_carton", "minimum_cartons", "is_active", "display_order")
    list_editable = ("is_active", "display_order")


@admin.register(BrandingRequest)
class BrandingRequestAdmin(admin.ModelAdmin):
    list_display = ("reference", "business_name", "option_name", "cartons", "estimated_total", "final_price", "status", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("reference", "business_name", "contact_person", "phone", "email")
    readonly_fields = ("reference", "option_name", "pricing_unit", "unit_price", "pieces_per_carton", "estimated_total", "created_at", "updated_at")


@admin.register(BrandingPartner)
class BrandingPartnerAdmin(admin.ModelAdmin):
    list_display = ("name", "website", "is_active", "display_order")
    list_editable = ("is_active", "display_order")
    search_fields = ("name",)
