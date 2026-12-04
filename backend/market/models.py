import hashlib
import hmac
import math

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from phonenumber_field.modelfields import PhoneNumberField


class User(AbstractUser):
    """
    This extends the User model from django-labs-account
    to add phonenumber related fields
    """

    phone_number = PhoneNumberField(null=True, blank=True)
    phone_verified = models.BooleanField(default=False)
    phone_verified_at = models.DateTimeField(null=True, blank=True)


class Offer(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "listing"], name="unique_offer_market"
            ),
            models.UniqueConstraint(
                fields=["listing"],
                condition=models.Q(status="accepted"),
                name="one_accepted_offer_per_listing",
            ),
        ]
        indexes = [
            models.Index(fields=["user"]),
            models.Index(fields=["listing"]),
            models.Index(fields=["created_at"]),
        ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="offers")
    listing = models.ForeignKey(
        "Listing", on_delete=models.CASCADE, related_name="offers_received"
    )
    offered_price = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)]
    )
    message = models.TextField(max_length=500, blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Offer for {self.listing} made by {self.user}"


class Notification(models.Model):
    class Type(models.TextChoices):
        OFFER_RECEIVED = "offer_received", "Offer Received"

    recipient = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="notifications"
    )
    offer = models.ForeignKey(
        "Offer",
        on_delete=models.CASCADE,
        related_name="notifications",
        null=True,
        blank=True,
    )
    type = models.CharField(max_length=50, choices=Type.choices)
    data = models.JSONField(default=dict, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "created_at"]),
        ]

    def __str__(self):
        return f"{self.type} notification for {self.recipient}"


class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        verbose_name_plural = "Categories"

    def __str__(self):
        return self.name


class Tag(models.Model):
    name = models.CharField(max_length=255)

    def __str__(self):
        return self.name


class Listing(models.Model):
    class Meta:
        indexes = [
            models.Index(fields=["title"]),
            models.Index(fields=["price"]),
            models.Index(fields=["created_at"]),
            models.Index(fields=["expires_at"]),
            models.Index(fields=["negotiable"]),
        ]

    seller = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="listings_created"
    )
    buyers = models.ManyToManyField(
        User, through=Offer, related_name="listings_offered", blank=True
    )
    tags = models.ManyToManyField(Tag, blank=True)
    favorites = models.ManyToManyField(
        User, related_name="listings_favorited", blank=True
    )

    title = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    external_link = models.URLField(max_length=255, null=True, blank=True)
    price = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)]
    )
    negotiable = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.title} by {self.seller}"


class Question(models.Model):
    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="questions"
    )
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="questions_asked"
    )
    question = models.TextField(max_length=500)
    answer = models.TextField(max_length=1000, blank=True)
    is_public = models.BooleanField(default=False)
    helpful_by = models.ManyToManyField(
        User, related_name="questions_found_helpful", blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"Question on {self.listing} by {self.user}"


class ListingImage(models.Model):
    # keep in sync with MAX_LISTING_IMAGES in frontend/lib/constants.ts
    MAX_PER_LISTING = 8
    MAX_SIZE_BYTES = 10 * 1024 * 1024  # checked before resize

    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="images"
    )
    image = models.ImageField(upload_to="marketplace/images")
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return f"Image for {self.listing}"


@receiver(post_delete, sender=ListingImage)
def delete_image_file(sender, instance, **kwargs):
    # also fires on cascade from Listing, so S3 doesn't accumulate orphans.
    # on_commit: a rolled-back delete must not lose the file
    if instance.image:
        storage, name = instance.image.storage, instance.image.name
        transaction.on_commit(lambda: storage.delete(name), robust=True)


class Item(Listing):
    class Condition(models.TextChoices):
        NEW = "NEW", "New"
        LIKE_NEW = "LIKE_NEW", "Used - Like New"
        GOOD = "GOOD", "Used - Good"
        FAIR = "FAIR", "Used - Fair"

    condition = models.CharField(
        max_length=50, choices=Condition.choices, default=Condition.NEW
    )
    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="items"
    )


class Sublet(Listing):
    street_address = models.CharField(max_length=255)
    beds = models.PositiveIntegerField()
    baths = models.PositiveIntegerField()
    start_date = models.DateField()
    end_date = models.DateField()
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.start_date >= self.end_date:
            raise ValidationError({"end_date": "End date must be after start date"})

    def _calculate_approximate_location(self, latitude, longitude):
        if latitude is None or longitude is None:
            return None, None

        lat_str = f"{float(latitude):.9f}"
        lon_str = f"{float(longitude):.9f}"
        seed = hmac.new(
            settings.SECRET_KEY.encode(),
            f"{lat_str}{lon_str}".encode(),
            hashlib.sha256,
        ).hexdigest()

        offset_factor = int(seed[:8], 16) / 0xFFFFFFFF

        offset_distance = 0.0005 + (offset_factor * 0.0013)
        angle = offset_factor * 2 * math.pi

        lat_offset = offset_distance * math.sin(angle)
        lon_offset = offset_distance * math.cos(angle)

        approx_lat = float(latitude) + lat_offset
        approx_lon = float(longitude) + lon_offset
        return approx_lat, approx_lon

    @property
    def approximate_location(self):
        if self.latitude is not None and self.longitude is not None:
            approximate_location = self._calculate_approximate_location(
                self.latitude, self.longitude
            )
            return approximate_location
        return None, None

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
