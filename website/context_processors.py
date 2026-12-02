from pathlib import Path

from .models import CompanyInfo, ContactInquiry

SITE_CSS = Path(__file__).resolve().parent / "static" / "website" / "css" / "site.css"


def css_version():
    """Changes whenever site.css is edited, so browsers fetch the new file
    instead of reusing a cached copy."""

    try:
        return int(SITE_CSS.stat().st_mtime)
    except OSError:
        return 0


# Shown until the company details are filled in
# (Django admin -> Website -> Company infos).
DEFAULT_COMPANY = {
    "company_name": "Panchamul",
    "tagline": "Nature's purest spring, bottled for you.",
    "address": "Rametar-04, Baglung, Gandaki Province, Nepal",
    "email": "rajbhandariandsonsbeverage@gmail.com",
}


def get_company():

    company = CompanyInfo.objects.first()

    if company is None:
        return CompanyInfo(**DEFAULT_COMPANY)

    # Fill blanks so the site never shows empty labels.
    for field in ("company_name", "address"):
        if not getattr(company, field):
            setattr(company, field, DEFAULT_COMPANY[field])

    return company


def website(request):

    context = {}

    path = request.path

    # Public site + auth pages need company details.
    if not path.startswith(("/dashboard/", "/dealer-portal/", "/admin/")):
        context["company"] = get_company()
        context["css_version"] = css_version()

    user = getattr(request, "user", None)

    if user is None or not user.is_authenticated:
        return context

    role = getattr(user, "role", "")

    if user.is_superuser or role == "SUPER_ADMIN":
        context["unread_inquiries"] = ContactInquiry.objects.filter(
            is_read=False
        ).count()

    if user.is_superuser or role in ("SUPER_ADMIN", "COMPANY_STAFF"):
        from branding.models import BrandingRequest

        context["new_branding_requests"] = BrandingRequest.objects.filter(
            status=BrandingRequest.NEW
        ).count()

    return context
