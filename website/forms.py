import re

from django import forms

from .models import ContactInquiry


def clean_nepal_phone(value):
    """Accept '98-4123 4567', '+977 9841234567', ...; return digits only."""

    phone = re.sub(r"[\s\-()]", "", value or "")

    if phone.startswith("+977"):
        phone = phone[4:]

    if not re.fullmatch(r"\d{7,10}", phone):
        raise forms.ValidationError(
            "Please enter a valid phone number (7 to 10 digits)."
        )

    return phone


SUBJECT_CHOICES = (
    ("General inquiry", "General inquiry"),
    ("Place an order", "Place an order"),
    ("Become a distributor", "Become a distributor"),
    ("Bulk / business supply", "Bulk / business supply"),
    ("Feedback", "Feedback"),
)

# ?subject=<key> in links like "Place Order" preselects the subject.
SUBJECT_KEYS = {
    "order": "Place an order",
    "distributor": "Become a distributor",
    "bulk": "Bulk / business supply",
    "feedback": "Feedback",
}


class ContactForm(forms.ModelForm):

    subject = forms.ChoiceField(
        choices=SUBJECT_CHOICES,
        initial="General inquiry",
    )

    # Honeypot: hidden from people, filled in by spam bots.
    website = forms.CharField(required=False)

    class Meta:

        model = ContactInquiry

        fields = ["name", "email", "phone", "subject", "message"]

        error_messages = {
            "name": {"required": "Please enter your full name."},
            "phone": {"required": "Please enter your phone number."},
            "message": {"required": "Please enter your message."},
        }

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.fields["email"].required = True
        self.fields["email"].error_messages.update({
            "required": "Please enter your email address.",
            "invalid": "Please enter a valid email address.",
        })

    def clean_name(self):

        name = self.cleaned_data["name"].strip()

        if len(name) < 2:
            raise forms.ValidationError("Please enter your full name.")

        return name

    def clean_phone(self):
        return clean_nepal_phone(self.cleaned_data["phone"])

    def clean_message(self):

        message = self.cleaned_data["message"].strip()

        if len(message) < 10:
            raise forms.ValidationError(
                "Please write a little more (at least 10 characters)."
            )

        return message

    def is_spam(self):
        return bool(self.cleaned_data.get("website"))
