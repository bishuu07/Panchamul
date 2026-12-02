import os
import time

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.decorators import company_required, super_admin_required
from accounts.utils import has_permission
from website.notifications import company_inbox, send_email

from .forms import BrandingOptionForm, BrandingPartnerForm, BrandingRequestForm, BrandingRequestUpdateForm
from .models import BrandingOption, BrandingPartner, BrandingRequest


# =====================================================
# PUBLIC: APPLY FOR CUSTOM-BRANDED BOTTLES
# =====================================================

THROTTLE_LIMIT = 3          # requests ...
THROTTLE_WINDOW = 30 * 60   # ... per 30 minutes per visitor session


def _throttled(request):

    now = time.time()

    recent = [
        t for t in request.session.get("branding_sent", [])
        if now - t < THROTTLE_WINDOW
    ]

    request.session["branding_sent"] = recent

    return len(recent) >= THROTTLE_LIMIT


def _money(value):
    return f"Rs. {value:,.2f}"


def price_line(pricing_unit, price, pieces_per_carton):
    """'Rs. 450.00 per carton (24 bottles)' or 'Rs. 18.00 per bottle'."""

    if pricing_unit == BrandingOption.PER_PIECE:
        return f"{_money(price)} per bottle"

    return f"{_money(price)} per carton ({pieces_per_carton} bottles)"


ATTACH_LIMIT = 8 * 1024 * 1024   # attach label files up to 8 MB to the email


def _send_new_request_emails(request, branding):

    details = (
        f"Reference:   {branding.reference}\n"
        f"Business:    {branding.business_name}\n"
        f"Contact:     {branding.contact_person}\n"
        f"Phone:       +977 {branding.phone}\n"
        f"Email:       {branding.email}\n"
        f"Address:     {branding.address}\n\n"
        f"Bottle:      {branding.option_name}\n"
        f"Cartons:     {branding.cartons} ({branding.total_pieces} bottles)\n"
        f"Price:       {price_line(branding.pricing_unit, branding.unit_price, branding.pieces_per_carton)}\n"
        f"Estimate:    {_money(branding.estimated_total)}\n"
        f"Needed by:   {branding.needed_by or '-'}\n\n"
        f"Label text:  {branding.label_text or '-'}\n"
        f"Notes:       {branding.notes or '-'}\n"
    )

    attachments = []

    if branding.label_file and branding.label_file.size <= ATTACH_LIMIT:
        with branding.label_file.open("rb") as label:
            attachments.append((
                os.path.basename(branding.label_file.name),
                label.read(),
                None,
            ))

    link = request.build_absolute_uri(
        reverse("branding:request_detail", args=[branding.pk])
    )

    send_email(
        subject=f"[Custom branding] {branding.reference} – {branding.business_name}",
        body=f"New custom-branding request from the website.\n\n{details}\nOpen in ERP: {link}\n",
        to=company_inbox(),
        reply_to=branding.email,
        attachments=attachments,
    )

    send_email(
        subject=f"We received your branding request {branding.reference}",
        body=(
            f"Hello {branding.contact_person},\n\n"
            f"Thank you for choosing Panchamul for your custom-branded water.\n"
            f"We have received your request. Our team will review your label and "
            f"send you a final quotation shortly.\n\n"
            f"{details}\n"
            f"The amount above is an estimate. The final price is confirmed in our quotation.\n\n"
            f"Panchamul – Rajbhandari & Sons Beverages Company"
        ),
        to=branding.email,
    )


def apply(request):

    options = BrandingOption.objects.filter(is_active=True)

    if request.method == "POST":

        form = BrandingRequestForm(request.POST, request.FILES)

        if _throttled(request):

            messages.error(
                request,
                "You have sent several requests already. Please wait a while or contact us directly.",
            )

        elif form.is_valid():

            if form.is_spam():
                return redirect("branding:apply_done")

            branding = form.save()

            request.session["branding_sent"] = request.session.get("branding_sent", []) + [time.time()]
            request.session["branding_reference"] = branding.reference

            _send_new_request_emails(request, branding)

            return redirect("branding:apply_done")

    else:

        initial = {}

        selected = request.GET.get("option")

        if selected and options.filter(pk=selected).exists():
            initial["option"] = selected

        first = options.first()
        if first:
            initial.setdefault("option", first.pk)
            initial["cartons"] = first.minimum_cartons

        form = BrandingRequestForm(initial=initial)

    return render(request, "branding/apply.html", {
        "page_title": "Custom Branded Water",
        "meta_description": "Get Panchamul spring water bottles printed with your own restaurant, hotel or company label.",
        "active": "branding",
        "options": options,
        "form": form,
        "partners": BrandingPartner.objects.filter(is_active=True),
    })


def apply_done(request):

    return render(request, "branding/apply_done.html", {
        "page_title": "Request Received",
        "active": "branding",
        "reference": request.session.pop("branding_reference", None),
    })


# =====================================================
# ERP: BRANDING REQUESTS
# =====================================================

@company_required("SALES", "can_view")
def request_list(request):

    requests_qs = BrandingRequest.objects.select_related("option")

    status = request.GET.get("status", "")
    search = request.GET.get("q", "").strip()

    if status:
        requests_qs = requests_qs.filter(status=status)

    if search:
        requests_qs = requests_qs.filter(
            Q(reference__icontains=search)
            | Q(business_name__icontains=search)
            | Q(contact_person__icontains=search)
            | Q(phone__icontains=search)
            | Q(email__icontains=search)
        )

    counts = dict(
        BrandingRequest.objects.values_list("status").annotate(n=Count("id"))
    )

    page = Paginator(requests_qs, 20).get_page(request.GET.get("page"))

    return render(request, "branding/request_list.html", {
        "page": page,
        "status": status,
        "search": search,
        "status_choices": [
            (value, label, counts.get(value, 0))
            for value, label in BrandingRequest.STATUS_CHOICES
        ],
        "total": sum(counts.values()),
    })


CUSTOMER_STATUS_MESSAGES = {
    BrandingRequest.QUOTED: "Your quotation is ready. Total price: {price}. Reply to this email or call us to confirm.",
    BrandingRequest.APPROVED: "Your order is approved (total {price}). We will start production soon.",
    BrandingRequest.IN_PRODUCTION: "Your custom-branded bottles are now in production.",
    BrandingRequest.DELIVERED: "Your custom-branded bottles have been delivered. Thank you for choosing Panchamul!",
    BrandingRequest.REJECTED: "Unfortunately we cannot take this request at the moment. Please contact us for details.",
}


def _email_customer_update(branding):

    template = CUSTOMER_STATUS_MESSAGES.get(branding.status)

    if not template:
        return False

    price = _money(branding.final_price) if branding.final_price is not None else "-"

    return send_email(
        subject=f"Update on your branding request {branding.reference}: {branding.get_status_display()}",
        body=(
            f"Hello {branding.contact_person},\n\n"
            f"{template.format(price=price)}\n\n"
            f"Reference: {branding.reference}\n"
            f"Bottle:    {branding.option_name}\n"
            f"Cartons:   {branding.cartons} ({branding.total_pieces} bottles)\n\n"
            f"Panchamul – Rajbhandari & Sons Beverages Company"
        ),
        to=branding.email,
        reply_to=None,
    )


@company_required("SALES", "can_view")
def request_detail(request, pk):

    branding = get_object_or_404(
        BrandingRequest.objects.select_related("option", "updated_by"),
        pk=pk,
    )

    can_edit = has_permission(request.user, "SALES", "can_edit")

    if request.method == "POST":

        if not can_edit:
            raise PermissionDenied

        old_status = branding.status

        form = BrandingRequestUpdateForm(request.POST, instance=branding)

        if form.is_valid():

            branding = form.save(commit=False)
            branding.updated_by = request.user
            branding.save()

            text = "Request updated."

            if (
                branding.status != old_status
                and request.POST.get("notify_customer")
                and _email_customer_update(branding)
            ):
                text = "Request updated and the customer was emailed."

            messages.success(request, text)

            return redirect("branding:request_detail", branding.pk)

    else:

        form = BrandingRequestUpdateForm(
            instance=branding,
            initial={"final_price": branding.final_price or branding.estimated_total},
        )

    label_is_image = bool(branding.label_file) and branding.label_file.name.lower().endswith(
        (".jpg", ".jpeg", ".png", ".webp")
    )

    return render(request, "branding/request_detail.html", {
        "branding": branding,
        "form": form,
        "can_edit": can_edit,
        "label_is_image": label_is_image,
        "price_line": price_line(branding.pricing_unit, branding.unit_price, branding.pieces_per_carton),
    })


# =====================================================
# ERP: BRANDING PRICES (company admin)
# =====================================================

@super_admin_required
def option_list(request):

    return render(request, "branding/option_list.html", {
        "options": BrandingOption.objects.annotate(request_count=Count("requests")),
    })


@super_admin_required
def option_form(request, pk=None):

    option = get_object_or_404(BrandingOption, pk=pk) if pk else None

    form = BrandingOptionForm(
        request.POST or None,
        request.FILES or None,
        instance=option,
    )

    if request.method == "POST" and form.is_valid():

        saved = form.save()

        messages.success(request, f"Saved {saved.name}.")

        return redirect("branding:option_list")

    return render(request, "branding/option_form.html", {
        "form": form,
        "option": option,
    })


@require_POST
@super_admin_required
def option_toggle(request, pk):

    option = get_object_or_404(BrandingOption, pk=pk)

    option.is_active = not option.is_active

    option.save(update_fields=["is_active", "updated_at"])

    messages.success(
        request,
        f"{option.name} is now {'shown on' if option.is_active else 'hidden from'} the website.",
    )

    return redirect("branding:option_list")


# =====================================================
# ERP: BRANDING PARTNERS (company admin)
# =====================================================

@super_admin_required
def partner_list(request):

    return render(request, "branding/partner_list.html", {
        "partners": BrandingPartner.objects.all(),
    })


@super_admin_required
def partner_form(request, pk=None):

    partner = get_object_or_404(BrandingPartner, pk=pk) if pk else None

    form = BrandingPartnerForm(
        request.POST or None,
        request.FILES or None,
        instance=partner,
    )

    if request.method == "POST" and form.is_valid():

        saved = form.save()

        messages.success(request, f"Saved {saved.name}.")

        return redirect("branding:partner_list")

    return render(request, "branding/partner_form.html", {
        "form": form,
        "partner": partner,
    })


@require_POST
@super_admin_required
def partner_toggle(request, pk):

    partner = get_object_or_404(BrandingPartner, pk=pk)

    partner.is_active = not partner.is_active

    partner.save(update_fields=["is_active", "updated_at"])

    messages.success(
        request,
        f"{partner.name} is now {'shown on' if partner.is_active else 'hidden from'} the website.",
    )

    return redirect("branding:partner_list")


@require_POST
@super_admin_required
def partner_delete(request, pk):

    partner = get_object_or_404(BrandingPartner, pk=pk)

    name = partner.name

    partner.image.delete(save=False)
    partner.delete()

    messages.success(request, f"Removed {name}.")

    return redirect("branding:partner_list")
