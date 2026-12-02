import os

from django import forms
from django.utils import timezone

from website.forms import clean_nepal_phone

from .models import BrandingOption, BrandingPartner, BrandingRequest


LABEL_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf", ".ai", ".eps", ".psd"}
LABEL_MAX_BYTES = 10 * 1024 * 1024


class BrandingRequestForm(forms.ModelForm):

    option = forms.ModelChoiceField(
        queryset=BrandingOption.objects.none(),
        empty_label=None,
        error_messages={"required": "Please choose a bottle."},
    )

    # Honeypot: hidden from people, filled in by spam bots.
    website = forms.CharField(required=False)

    class Meta:

        model = BrandingRequest

        fields = [
            "business_name", "contact_person", "phone", "email", "address",
            "option", "cartons", "label_file", "label_text", "needed_by", "notes",
        ]

        widgets = {
            "needed_by": forms.DateInput(attrs={"type": "date"}),
        }

        error_messages = {
            "business_name": {"required": "Please enter your business name."},
            "contact_person": {"required": "Please enter a contact person."},
            "phone": {"required": "Please enter a phone number."},
            "email": {
                "required": "Please enter your email.",
                "invalid": "Please enter a valid email address.",
            },
            "address": {"required": "Please enter the delivery address."},
            "cartons": {"required": "Please enter the number of cartons."},
        }

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.fields["option"].queryset = BrandingOption.objects.filter(is_active=True)

    def clean_phone(self):
        return clean_nepal_phone(self.cleaned_data["phone"])

    def clean_label_file(self):

        upload = self.cleaned_data.get("label_file")

        if not upload:
            return upload

        extension = os.path.splitext(upload.name)[1].lower()

        if extension not in LABEL_EXTENSIONS:
            raise forms.ValidationError(
                "Please upload a JPG, PNG, WEBP, PDF, AI, EPS or PSD file."
            )

        if upload.size > LABEL_MAX_BYTES:
            raise forms.ValidationError("The file is too large (maximum 10 MB).")

        return upload

    def clean_needed_by(self):

        needed_by = self.cleaned_data.get("needed_by")

        if needed_by and needed_by < timezone.localdate():
            raise forms.ValidationError("Please choose a date in the future.")

        return needed_by

    def clean(self):

        cleaned = super().clean()

        option = cleaned.get("option")
        cartons = cleaned.get("cartons")

        if option and cartons is not None and cartons < option.minimum_cartons:
            self.add_error(
                "cartons",
                f"The minimum order for {option.name} is {option.minimum_cartons} cartons.",
            )

        if not cleaned.get("label_file") and not (cleaned.get("label_text") or "").strip():
            self.add_error(
                "label_file",
                "Please upload your logo / label, or describe it in the text box.",
            )

        return cleaned

    def is_spam(self):
        return bool(self.cleaned_data.get("website"))

    def save(self, commit=True):

        request = super().save(commit=False)

        request.apply_option(self.cleaned_data["option"])

        if commit:
            request.save()

        return request


class BrandingOptionForm(forms.ModelForm):

    class Meta:

        model = BrandingOption

        fields = [
            "name", "description", "image", "pieces_per_carton",
            "pricing_unit", "price", "minimum_cartons", "display_order", "is_active",
        ]

        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
        }


class BrandingRequestUpdateForm(forms.ModelForm):
    """Company side: status, final quote and internal note."""

    class Meta:

        model = BrandingRequest

        fields = ["status", "final_price", "admin_note"]

        widgets = {
            "admin_note": forms.Textarea(attrs={"rows": 4}),
        }

    def clean(self):

        cleaned = super().clean()

        status = cleaned.get("status")

        if (
            status in (BrandingRequest.QUOTED, BrandingRequest.APPROVED)
            and cleaned.get("final_price") is None
        ):
            self.add_error("final_price", "Enter the final price before quoting or approving.")

        return cleaned


class BrandingPartnerForm(forms.ModelForm):

    class Meta:

        model = BrandingPartner

        fields = ["name", "image", "website", "display_order", "is_active"]
