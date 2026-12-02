import time

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.views.decorators.http import require_POST

from accounts.decorators import super_admin_required
from branding.models import BrandingPartner

from .context_processors import get_company
from .forms import SUBJECT_KEYS, ContactForm
from .models import ContactInquiry, WebsiteGallery, WebsiteProduct
from .notifications import notify_company


# Shown on the site until products are added in Django admin.
FALLBACK_PRODUCTS = (
    {
        "name": "500 ml",
        "description": "A compact, lightweight bottle – perfect for travel, work, school and everyday hydration on the go.",
        "image": "website/images/product.webp",
    },
    {
        "name": "1 Liter",
        "description": "Our everyday 1-liter bottle with a comfortable grip, filled with fresh, naturally sourced spring water.",
        "image": "website/images/full-bottle.webp",
    },
    {
        "name": "1 Liter Square",
        "description": "A modern square design that is easy to store and carry, with the same pure, refreshing spring water.",
        "image": "website/images/full-bottle.webp",
    },
    {
        "name": "20 Liter Jar",
        "description": "A reliable supply of pure spring water for homes, offices and commercial spaces.",
        "image": "website/images/hero-bottle.webp",
    },
)


def _products():
    """Active products as plain dicts, or the fallback list."""

    products = [
        {
            "name": p.name,
            "description": p.description,
            "image_url": p.image.url if p.image else static("website/images/full-bottle.webp"),
        }
        for p in WebsiteProduct.objects.filter(is_active=True).order_by("display_order", "-id")
    ]

    if products:
        return products

    return [
        {**p, "image_url": static(p["image"])}
        for p in FALLBACK_PRODUCTS
    ]


def _gallery(category):
    return WebsiteGallery.objects.filter(
        is_active=True,
        category=category,
    ).order_by("display_order", "-id")


# -------------------------------------------------
# PUBLIC PAGES
# -------------------------------------------------

def home(request):

    return render(request, "home.html", {
        "page_title": "Nature's Purest Spring, Bottled For You",
        "active": "home",
        "products": _products()[:4],
        "gallery": _gallery("GALLERY")[:8],
        "certificates": _gallery("CERTIFICATE")[:6],
        "partners": BrandingPartner.objects.filter(is_active=True),
    })


def about(request):

    return render(request, "aboutus.html", {
        "page_title": "About Us",
        "meta_description": "The story, mission and values behind Panchamul natural spring water.",
        "active": "about",
    })


def services(request):

    return render(request, "services.html", {
        "page_title": "Our Services",
        "meta_description": "Panchamul spring water products, home and office delivery, bulk and business supply across Nepal.",
        "active": "services",
        "products": _products(),
    })


# -------------------------------------------------
# CONTACT
# -------------------------------------------------

THROTTLE_LIMIT = 3          # messages ...
THROTTLE_WINDOW = 10 * 60   # ... per 10 minutes per visitor session


def _throttled(request):

    now = time.time()

    recent = [
        t for t in request.session.get("contact_sent", [])
        if now - t < THROTTLE_WINDOW
    ]

    request.session["contact_sent"] = recent

    return len(recent) >= THROTTLE_LIMIT


def _remember_sent(request):

    request.session["contact_sent"] = (
        request.session.get("contact_sent", []) + [time.time()]
    )


def _notify_company(request, inquiry):
    """Email the company about a new inquiry. Never breaks the form."""

    notify_company(
        subject=f"[Website] {inquiry.subject} – {inquiry.name}",
        body=(
            f"New message from the website contact form.\n\n"
            f"Name:    {inquiry.name}\n"
            f"Email:   {inquiry.email}\n"
            f"Phone:   +977 {inquiry.phone}\n"
            f"Subject: {inquiry.subject}\n\n"
            f"{inquiry.message}\n\n"
            f"--\nView all inquiries: "
            f"{request.build_absolute_uri('/dashboard/website/inquiries/')}"
        ),
        reply_to=inquiry.email or None,
    )


def contact(request):

    if request.method == "POST":

        form = ContactForm(request.POST)

        if _throttled(request):

            messages.error(
                request,
                "You have sent several messages already. "
                "Please wait a few minutes or call us directly."
            )

        elif form.is_valid():

            # Bots fill the hidden field: pretend it worked, save nothing.
            if not form.is_spam():
                inquiry = form.save()
                _notify_company(request, inquiry)

            _remember_sent(request)

            messages.success(
                request,
                "Thank you! Your message has been sent. "
                "We will get back to you soon."
            )

            return redirect("website:contact")

    else:

        subject = SUBJECT_KEYS.get(request.GET.get("subject", ""))

        form = ContactForm(
            initial={"subject": subject} if subject else None
        )

    company = get_company()

    return render(request, "contact.html", {
        "page_title": "Contact Us",
        "meta_description": "Contact Panchamul for orders, distribution and bulk spring water supply.",
        "active": "contact",
        "form": form,
        "map_query": company.address,
    })


# -------------------------------------------------
# ERP: WEBSITE INQUIRIES (super admin)
# -------------------------------------------------

@super_admin_required
def inquiry_list(request):

    inquiries = ContactInquiry.objects.order_by("is_read", "-created_at")

    status = request.GET.get("status", "")
    search = request.GET.get("q", "").strip()

    if status == "unread":
        inquiries = inquiries.filter(is_read=False)
    elif status == "read":
        inquiries = inquiries.filter(is_read=True)

    if search:
        inquiries = inquiries.filter(
            Q(name__icontains=search)
            | Q(email__icontains=search)
            | Q(phone__icontains=search)
            | Q(subject__icontains=search)
            | Q(message__icontains=search)
        )

    page = Paginator(inquiries, 20).get_page(request.GET.get("page"))

    return render(request, "website/inquiry_list.html", {
        "page": page,
        "status": status,
        "search": search,
    })


@require_POST
@super_admin_required
def inquiry_toggle_read(request, pk):

    inquiry = get_object_or_404(ContactInquiry, pk=pk)

    inquiry.is_read = not inquiry.is_read

    inquiry.save(update_fields=["is_read"])

    return redirect(request.POST.get("next") or "website:inquiry_list")


@require_POST
@super_admin_required
def inquiry_delete(request, pk):

    get_object_or_404(ContactInquiry, pk=pk).delete()

    messages.success(request, "Inquiry deleted.")

    return redirect("website:inquiry_list")
