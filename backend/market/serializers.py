from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as ModelValidationError
from django.utils import timezone
from PIL import Image
from profanity_check import predict
from rest_framework.serializers import (
    BooleanField,
    CharField,
    DateTimeField,
    ImageField,
    ModelSerializer,
    SerializerMethodField,
    SlugRelatedField,
    URLField,
    ValidationError,
)

from market.mixins import ListingTypeMixin
from market.models import (
    Category,
    Item,
    Listing,
    ListingImage,
    Notification,
    Offer,
    Question,
    Sublet,
    Tag,
)
from utils.images import resize_image


User = get_user_model()


class UserSerializer(ModelSerializer):
    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "phone_number",
            "phone_verified",
        ]
        read_only_fields = fields


class TagSerializer(ModelSerializer):
    class Meta:
        model = Tag
        fields = ["name"]
        read_only_fields = fields


class OfferSerializer(ModelSerializer):
    user = UserSerializer(read_only=True)

    class Meta:
        model = Offer
        fields = [
            "id",
            "user",
            "listing",
            "offered_price",
            "message",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "created_at", "user", "status"]

    def create(self, validated_data):
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)


class OfferStatusSerializer(ModelSerializer):
    class Meta:
        model = Offer
        fields = ["id", "status"]
        read_only_fields = ["id"]

    # any transition is allowed (e.g. accepted -> pending/rejected to revert), but a
    # listing can have only one accepted offer; the DB constraint covers races
    def validate_status(self, value):
        if (
            value == Offer.Status.ACCEPTED
            and Offer.objects.filter(
                listing_id=self.instance.listing_id, status=Offer.Status.ACCEPTED
            )
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise ValidationError(
                "This listing already has an accepted offer. "
                "Revert or reject it before accepting another."
            )
        return value


class OfferDetailsSerializer(ModelSerializer):
    """
    Allows the offer owner to edit the offer's offered_price and message.
    Status is intentionally read-only (managed by the listing owner).
    """

    class Meta:
        model = Offer
        fields = ["id", "offered_price", "message", "status"]
        read_only_fields = ["id", "status"]

    def validate(self, attrs):
        if self.instance and self.instance.status != Offer.Status.PENDING:
            state = self.instance.get_status_display().lower()
            raise ValidationError(
                f"This offer has already been {state} and can no longer be edited."
            )
        return attrs

    def update(self, instance, validated_data):
        # Update only editable fields, and check status in the write itself.
        # A stale pending instance must never undo a seller's decision.
        if validated_data and not Offer.objects.filter(
            pk=instance.pk, status=Offer.Status.PENDING
        ).update(**validated_data):
            raise ValidationError(
                "This offer is no longer pending and cannot be edited."
            )
        instance.refresh_from_db()
        return instance


class QuestionUserSerializer(ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "first_name", "last_name"]
        read_only_fields = fields


class QuestionSerializer(ModelSerializer):
    user = QuestionUserSerializer(read_only=True)
    helpful_count = SerializerMethodField()
    is_helpful = SerializerMethodField()

    class Meta:
        model = Question
        fields = [
            "id",
            "user",
            "question",
            "answer",
            "is_public",
            "created_at",
            "answered_at",
            "helpful_count",
            "is_helpful",
        ]
        read_only_fields = [
            "id",
            "user",
            "answer",
            "is_public",
            "created_at",
            "answered_at",
        ]

    # the list view annotates these; single-object responses fall back to a query
    def get_helpful_count(self, obj):
        if hasattr(obj, "helpful_count"):
            return obj.helpful_count
        return obj.helpful_by.count()

    def get_is_helpful(self, obj):
        if hasattr(obj, "is_helpful"):
            return obj.is_helpful
        return obj.helpful_by.filter(pk=self.context["request"].user.pk).exists()


class QuestionAnswerSerializer(ModelSerializer):
    class Meta:
        model = Question
        fields = ["answer", "is_public"]

    def update(self, instance, validated_data):
        answer = validated_data.get("answer", instance.answer)
        if answer != instance.answer:
            validated_data["answered_at"] = timezone.now() if answer else None
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        return QuestionSerializer(instance, context=self.context).data


class NotificationSerializer(ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "type", "data", "read_at", "created_at"]
        read_only_fields = fields


# Create/Update Image Serializer
class ListingImageSerializer(ModelSerializer):
    image = ImageField(write_only=True, required=False, allow_null=True)

    class Meta:
        model = ListingImage
        fields = "__all__"

    def validate_image(self, value):
        if not value:
            return value
        if value.size > ListingImage.MAX_SIZE_BYTES:
            raise ValidationError("Image must be 10MB or smaller.")
        try:
            return resize_image(value)
        except (OSError, ValueError, Image.DecompressionBombError) as e:
            # verify() passes some broken files (e.g. truncated JPEGs); decoding is
            # the real check
            raise ValidationError("Upload a valid image.") from e


# Browse images
class ListingImageURLSerializer(ModelSerializer):
    image_url = SerializerMethodField()

    # relative (/media/...) in dev, absolute S3 url in prod; frontend's mediaUrl
    # resolves relative paths. Don't build_absolute_uri: server-side fetches come
    # in as backend:8000, a host the browser can't reach.
    def get_image_url(self, obj):
        return obj.image.url if obj.image else None

    class Meta:
        model = ListingImage
        fields = ["id", "image_url", "order"]
        read_only_fields = fields


class ItemDataSerializer(ModelSerializer):
    category = SlugRelatedField(slug_field="name", read_only=True)
    condition = SerializerMethodField()
    condition_code = CharField(source="condition", read_only=True)

    class Meta:
        model = Item
        fields = ["condition", "condition_code", "category"]

    def get_condition(self, obj):
        return obj.get_condition_display()


class SubletDataSerializer(ModelSerializer):
    latitude = SerializerMethodField()
    longitude = SerializerMethodField()

    class Meta:
        model = Sublet
        fields = [
            "street_address",
            "beds",
            "baths",
            "start_date",
            "end_date",
            "latitude",
            "longitude",
        ]

    def get_latitude(self, obj):
        approx_lat, _ = obj.approximate_location
        if approx_lat is not None:
            return float(approx_lat)
        return None

    def get_longitude(self, obj):
        _, approx_lon = obj.approximate_location
        if approx_lon is not None:
            return float(approx_lon)
        return None


# Unified serializer for all listing types (Items and Sublets); used for CRUD operations
class ListingSerializer(ListingTypeMixin, ModelSerializer):
    LISTING_TYPE_CONFIG = {
        "item": {
            "required_fields": ["condition", "category"],
            "model": Item,
        },
        "sublet": {
            "required_fields": [
                "street_address",
                "beds",
                "baths",
                "start_date",
                "end_date",
            ],
            "model": Sublet,
        },
    }

    images = ListingImageURLSerializer(many=True, read_only=True)
    tags = SlugRelatedField(
        many=True,
        slug_field="name",
        queryset=Tag.objects.all(),
        required=False,
        allow_empty=True,
    )
    seller = UserSerializer(read_only=True)
    listing_type = SerializerMethodField()
    additional_data = SerializerMethodField()
    is_favorited = SerializerMethodField()
    external_link = URLField(required=False, allow_blank=True, allow_null=True)
    negotiable = BooleanField(required=False, default=True)
    expires_at = DateTimeField(required=False, allow_null=True)

    class Meta:
        model = Listing
        fields = [
            "id",
            "seller",
            "buyers",
            "tags",
            "favorites",
            "title",
            "description",
            "external_link",
            "price",
            "negotiable",
            "created_at",
            "expires_at",
            "images",
            "listing_type",
            "additional_data",
            "is_favorited",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "seller",
            "buyers",
            "images",
            "favorites",
        ]

    def validate(self, attrs):
        if not self.instance:
            listing_type = self.initial_data.get("listing_type")
            additional_data = self.initial_data.get("additional_data", {})

            if not listing_type:
                raise ValidationError(
                    {"listing_type": "This field is required for creating a listing."}
                )

            if listing_type not in self.LISTING_TYPE_CONFIG:
                valid_types = ", ".join(self.LISTING_TYPE_CONFIG.keys())
                raise ValidationError(
                    {"listing_type": f"Must be one of: {valid_types}"}
                )

            config = self.LISTING_TYPE_CONFIG[listing_type]
            required_fields = config["required_fields"]

            missing_fields = [f for f in required_fields if f not in additional_data]
            if missing_fields:
                raise ValidationError(
                    {
                        "additional_data": dict.fromkeys(
                            missing_fields, f"This field is required for {listing_type}"
                        )
                    }
                )

        return super().validate(attrs)

    def get_is_favorited(self, obj):
        request = self.context.get("request")
        if not request or not request.user or not request.user.is_authenticated:
            return False
        return request.user.listings_favorited.filter(id=obj.id).exists()

    def validate_title(self, value):
        if self.contains_profanity(value):
            raise ValidationError("The title contains inappropriate language.")
        return value

    def validate_description(self, value):
        if self.contains_profanity(value):
            raise ValidationError("The description contains inappropriate language.")
        return value

    def contains_profanity(self, text):
        return predict([text])[0]

    def create(self, validated_data):
        validated_data["seller"] = self.context["request"].user

        listing_type = self.initial_data.get("listing_type")
        additional_data = self.initial_data.get("additional_data", {})

        create_method_name = f"_create_{listing_type}"
        create_method = getattr(self, create_method_name, None)

        if not create_method:
            valid_types = ", ".join(self.LISTING_TYPE_CONFIG.keys())
            raise ValidationError({"listing_type": f"Must be one of: {valid_types}"})

        try:
            return create_method(validated_data, additional_data)
        except ModelValidationError as e:
            raise ValidationError(
                e.message_dict if hasattr(e, "message_dict") else e.messages
            ) from e

    def _create_item(self, validated_data, additional_data):
        category_name = additional_data.get("category")
        category = Category.objects.filter(name=category_name).first()
        if not category:
            raise ValidationError(
                {
                    "additional_data": {
                        "category": f"Category '{category_name}' does not exist."
                    }
                }
            )

        tags = validated_data.pop("tags", None)

        item = Item.objects.create(
            condition=additional_data.get("condition"),
            category=category,
            **validated_data,
        )

        if tags:
            item.tags.set(tags)

        return item

    def _create_sublet(self, validated_data, additional_data):
        tags = validated_data.pop("tags", None)

        latitude = additional_data.get("latitude")
        longitude = additional_data.get("longitude")

        if latitude is not None:
            latitude = float(latitude)
        if longitude is not None:
            longitude = float(longitude)

        sublet = Sublet.objects.create(
            street_address=additional_data.get("street_address"),
            beds=additional_data.get("beds"),
            baths=additional_data.get("baths"),
            start_date=additional_data.get("start_date"),
            end_date=additional_data.get("end_date"),
            latitude=latitude,
            longitude=longitude,
            **validated_data,
        )

        if tags:
            sublet.tags.set(tags)

        return sublet

    def update(self, instance, validated_data):
        listing_type = self.initial_data.get("listing_type")
        additional_data = self.initial_data.get("additional_data", {})

        try:
            tags = validated_data.pop("tags", None)
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            if tags:
                instance.tags.set(tags)

            if listing_type and listing_type != self.get_listing_type(instance):
                raise ValidationError(
                    {"listing_type": "Cannot change listing type on update."}
                )

            if additional_data:
                if self.get_listing_type(instance) == "item":
                    self._update_item(instance, additional_data)
                elif self.get_listing_type(instance) == "sublet":
                    self._update_sublet(instance, additional_data)

            instance.save()
            return instance

        except ModelValidationError as e:
            raise ValidationError(
                e.message_dict if hasattr(e, "message_dict") else e.messages
            ) from e

    def _update_item(self, instance, additional_data):
        item = instance.item
        if "condition" in additional_data:
            item.condition = additional_data["condition"]

        if "category" in additional_data:
            category = Category.objects.filter(name=additional_data["category"]).first()
            if category:
                item.category = category
        item.full_clean()
        item.save()

    def _update_sublet(self, instance, additional_data):
        sublet = instance.sublet
        str_fields = ["street_address", "beds", "baths", "start_date", "end_date"]
        float_fields = ["latitude", "longitude"]
        for field in str_fields:
            if field in additional_data:
                setattr(sublet, field, additional_data[field])

        for field in float_fields:
            if field in additional_data:
                value = additional_data[field]
                setattr(sublet, field, float(value) if value is not None else None)
        sublet.full_clean()
        sublet.save()


# Read-only serializer for use when reading a single listing
class ListingSerializerPublic(ListingTypeMixin, ModelSerializer):
    buyer_count = SerializerMethodField()
    favorite_count = SerializerMethodField()
    is_favorited = SerializerMethodField()
    tags = SlugRelatedField(many=True, slug_field="name", queryset=Tag.objects.all())
    images = ListingImageURLSerializer(many=True)
    seller = UserSerializer(read_only=True)
    listing_type = SerializerMethodField()
    additional_data = SerializerMethodField()

    class Meta:
        model = Listing
        fields = [
            "id",
            "seller",
            "buyer_count",
            "tags",
            "title",
            "description",
            "external_link",
            "price",
            "negotiable",
            "created_at",
            "expires_at",
            "images",
            "favorite_count",
            "listing_type",
            "additional_data",
            "is_favorited",
        ]
        read_only_fields = fields

    def get_buyer_count(self, obj):
        return obj.buyers.count()

    def get_favorite_count(self, obj):
        return obj.favorites.count()

    def get_is_favorited(self, obj):
        request = self.context.get("request")
        if not request or not request.user or not request.user.is_authenticated:
            return False
        return request.user.listings_favorited.filter(id=obj.id).exists()


# Read-only serializer for use when pulling all listings /etc
class ListingSerializerList(ListingTypeMixin, ModelSerializer):
    favorite_count = SerializerMethodField()
    tags = SlugRelatedField(many=True, slug_field="name", queryset=Tag.objects.all())
    images = ListingImageURLSerializer(many=True)
    seller = UserSerializer(read_only=True)
    listing_type = SerializerMethodField()
    additional_data = SerializerMethodField()

    class Meta:
        model = Listing
        fields = [
            "id",
            "seller",
            "tags",
            "title",
            "price",
            "expires_at",
            "images",
            "favorite_count",
            "listing_type",
            "additional_data",
        ]
        read_only_fields = fields

    def get_favorite_count(self, obj):
        return obj.favorites.count()
