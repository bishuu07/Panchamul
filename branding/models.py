from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class BrandingOption(models.Model):
    """
    A bottle that can be printed with a customer's own label,
    priced by the company admin per carton or per piece.
    """

    PER_CARTON = "PER_CARTON"
    PER_PIECE = "PER_PIECE"

    PRICING_CHOICES = (
        (PER_CARTON, "Per carton"),
        (PER_PIECE, "Per piece (bottle)"),
    )

    name = models.CharField(
        max_length=100,
        help_text="e.g. 500 ml bottle",
    )

    description = models.TextField(blank=True)

    image = models.ImageField(
        upload_to="branding/options/",
        blank=True,
        null=True,
    )

    pieces_per_carton = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        help_text="Bottles in one carton.",
    )

    pricing_unit = models.CharField(
        max_length=20,
        choices=PRICING_CHOICES,
        default=PER_CARTON,
    )

    price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Price for one carton or one piece, depending on pricing unit.",
    )

    minimum_cartons = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )

    is_active = models.BooleanField(
        default=True,
        help_text="Only active options are offered on the website.",
    )

    display_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("display_order", "name")

    def __str__(self):
        return self.name

    @property
    def carton_price(self):

        if self.pricing_unit == self.PER_PIECE:
            return self.price * self.pieces_per_carton

        return self.price

    @property
    def piece_price(self):

        if self.pricing_unit == self.PER_CARTON:
            return (self.price / self.pieces_per_carton).quantize(Decimal("0.01"))

        return self.price

    def estimate(self, cartons):
        return self.carton_price * cartons


class BrandingRequest(models.Model):
    """A customer's application for bottles printed with their own label."""

    NEW = "NEW"
    QUOTED = "QUOTED"
    APPROVED = "APPROVED"
    IN_PRODUCTION = "IN_PRODUCTION"
    DELIVERED = "DELIVERED"
    REJECTED = "REJECTED"

    STATUS_CHOICES = (
        (NEW, "New"),
        (QUOTED, "Quoted"),
        (APPROVED, "Approved"),
        (IN_PRODUCTION, "In production"),
        (DELIVERED, "Delivered"),
        (REJECTED, "Rejected"),
    )

    reference = models.CharField(
        max_length=30,
        unique=True,
        blank=True,
        editable=False,
    )

    # ---------- customer ----------
    business_name = models.CharField(max_length=200)
    contact_person = models.CharField(max_length=200)
    phone = models.CharField(max_length=20)
    email = models.EmailField()
    address = models.TextField()

    # ---------- order ----------
    option = models.ForeignKey(
        BrandingOption,
        on_delete=models.SET_NULL,
        null=True,
        related_name="requests",
    )

    cartons = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    # Price at the time of the request, so later price changes
    # never alter what the customer was shown.
    option_name = models.CharField(max_length=100)
    pricing_unit = models.CharField(max_length=20, choices=BrandingOption.PRICING_CHOICES)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    pieces_per_carton = models.PositiveIntegerField()
    estimated_total = models.DecimalField(max_digits=14, decimal_places=2)

    # ---------- label ----------
    label_file = models.FileField(
        upload_to="branding/labels/%Y/%m/",
        blank=True,
        help_text="Logo or label design.",
    )

    label_text = models.TextField(
        blank=True,
        help_text="Text / design instructions for the label.",
    )

    needed_by = models.DateField(null=True, blank=True)

    notes = models.TextField(blank=True)

    # ---------- company side ----------
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=NEW,
    )

    final_price = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Total quoted to the customer.",
    )

    admin_note = models.TextField(
        blank=True,
        help_text="Internal note, not shown to the customer.",
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.reference} – {self.business_name}"

    @property
    def total_pieces(self):
        return self.cartons * self.pieces_per_carton

    @property
    def is_open(self):
        return self.status not in (self.DELIVERED, self.REJECTED)

    def apply_option(self, option):
        """Copy the option's current price onto this request."""

        self.option = option
        self.option_name = option.name
        self.pricing_unit = option.pricing_unit
        self.unit_price = option.price
        self.pieces_per_carton = option.pieces_per_carton
        self.estimated_total = option.estimate(self.cartons)

    def save(self, *args, **kwargs):

        super().save(*args, **kwargs)

        if not self.reference:
            self.reference = f"BR-{self.created_at:%Y%m}-{self.pk:04d}"
            super().save(update_fields=["reference"])


class BrandingPartner(models.Model):
    """A business whose custom-branded bottle is shown on the website."""

    name = models.CharField(max_length=150)

    image = models.ImageField(
        upload_to="branding/partners/",
        help_text="Photo of their branded bottle (transparent PNG / WEBP looks best).",
    )

    website = models.URLField(blank=True)

    is_active = models.BooleanField(
        default=True,
        help_text="Only active partners are shown on the website.",
    )

    display_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("display_order", "name")

    def __str__(self):
        return self.name
