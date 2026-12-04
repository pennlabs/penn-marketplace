import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone
from rest_framework import exceptions, mixins, status, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.generics import (
    CreateAPIView,
    DestroyAPIView,
    ListAPIView,
    RetrieveAPIView,
    UpdateAPIView,
    get_object_or_404,
)
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from market.mixins import DefaultOrderMixin
from market.models import Listing, ListingImage, Notification, Offer, Question, Tag
from market.notifications import notify
from market.pagination import PageSizeOffsetPagination
from market.permissions import (
    IsSuperUser,
    ListingImageOwnerPermission,
    ListingOwnerOffersPermission,
    ListingOwnerPermission,
    OfferOwnerPermission,
)
from market.serializers import (
    ListingImageSerializer,
    ListingImageURLSerializer,
    ListingSerializer,
    ListingSerializerList,
    ListingSerializerPublic,
    NotificationSerializer,
    OfferDetailsSerializer,
    OfferSerializer,
    OfferStatusSerializer,
    QuestionAnswerSerializer,
    QuestionSerializer,
    TagSerializer,
    UserSerializer,
)
from utils.sms import generate_verification_code, send_verification_sms


logger = logging.getLogger(__name__)
User = get_user_model()


class Tags(ListAPIView, DefaultOrderMixin):
    serializer_class = TagSerializer
    pagination_class = PageSizeOffsetPagination

    def get_queryset(self):
        return Tag.objects.all()


class UserFavorites(ListAPIView, DefaultOrderMixin):
    serializer_class = ListingSerializerList
    permission_classes = [IsAuthenticated]
    pagination_class = PageSizeOffsetPagination

    def get_queryset(self):
        user = self.request.user
        return user.listings_favorited.all()


# TODO: Can add feature to filter for active offers only
class OffersMade(ListAPIView, DefaultOrderMixin):
    serializer_class = OfferSerializer
    permission_classes = [IsAuthenticated | IsSuperUser]
    pagination_class = PageSizeOffsetPagination

    def get_queryset(self):
        user = self.request.user
        return Offer.objects.filter(user=user).select_related("user")


class OffersReceived(ListAPIView, DefaultOrderMixin):
    serializer_class = OfferSerializer
    permission_classes = [IsAuthenticated | IsSuperUser]
    pagination_class = PageSizeOffsetPagination

    def get_queryset(self):
        user = self.request.user
        return Offer.objects.filter(listing__seller=user).select_related("user")


class NotificationsList(ListAPIView):
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = PageSizeOffsetPagination

    def get_queryset(self):
        queryset = self.request.user.notifications.all()
        if self.request.query_params.get("unread", "").lower() == "true":
            queryset = queryset.filter(read_at__isnull=True)
        return queryset


class Listings(viewsets.ModelViewSet, DefaultOrderMixin):
    """
    list:
    Returns a list of Listings that match query parameters.
    Supports filtering by type (item/sublet) and type-specific fields.

    create:
    Create a Listing (Item or Sublet based on listing_type).

    partial_update:
    Update certain fields in the Listing. Only the owner can edit it.

    destroy:
    Delete a Listing.
    """

    permission_classes = [ListingOwnerPermission | IsSuperUser]
    serializer_class = ListingSerializer
    pagination_class = PageSizeOffsetPagination

    def get_queryset(self):
        return Listing.objects.select_related("item", "sublet").prefetch_related(
            "tags", "images"
        )

    def get_serializer_class(self):
        if self.action == "list":
            return ListingSerializerList
        elif self.action == "retrieve":
            return ListingSerializerPublic
        else:
            return ListingSerializer

    @staticmethod
    def get_filter_dict(listing_type):
        base_filters = {
            "title": "title__icontains",
            "min_price": "price__gte",
            "max_price": "price__lte",
            "negotiable": "negotiable",
        }

        item_filters = {
            "condition": "item__condition",
            "category": "item__category__name",
        }

        sublet_filters = {
            "beds": "sublet__beds",
            "baths": "sublet__baths",
            "address": "sublet__street_address__icontains",
        }

        if listing_type == "item":
            return {**base_filters, **item_filters}
        elif listing_type == "sublet":
            return {**base_filters, **sublet_filters}
        else:
            return base_filters

    def list(self, request, *args, **kwargs):
        """
        Returns a list of Listings that match query parameters.
        Supports filtering by type and type-specific fields.
        """
        queryset = self.get_queryset()

        listing_type = request.query_params.get("type", "").lower()
        if listing_type == "item":
            queryset = queryset.filter(item__isnull=False)
        elif listing_type == "sublet":
            queryset = queryset.filter(sublet__isnull=False)

        filter_dict = self.get_filter_dict(listing_type)

        for param, field in filter_dict.items():
            if param_value := request.query_params.get(param):
                queryset = queryset.filter(**{field: param_value})

        for tag in request.query_params.getlist("tags"):
            queryset = queryset.filter(tags__name=tag)

        if start_date := request.query_params.get("start_date"):
            queryset = queryset.filter(sublet__start_date__gte=start_date)
        if end_date := request.query_params.get("end_date"):
            queryset = queryset.filter(sublet__end_date__lte=end_date)

        if request.query_params.get("seller", "false").lower() == "true":
            queryset = queryset.filter(seller=request.user)
        else:
            # Show listings that are not expired, or have no expiration
            now = timezone.now()
            queryset = queryset.filter(
                Q(expires_at__gte=now) | Q(expires_at__isnull=True)
            )

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.seller == request.user:
            serializer_class = ListingSerializer
        else:
            serializer_class = ListingSerializerPublic
        serializer = serializer_class(instance, context={"request": request})
        return Response(serializer.data)


# TODO: This doesn't use CreateAPIView's functionality
# since we overrode the create method.
# Think about if there's a better way
class CreateImages(CreateAPIView):
    serializer_class = ListingImageSerializer
    http_method_names = ["post"]
    permission_classes = [ListingOwnerPermission | IsSuperUser]
    parser_classes = (
        MultiPartParser,
        FormParser,
    )

    def get_queryset(self, *args, **kwargs):
        listing = get_object_or_404(Listing, id=int(self.kwargs["listing_id"]))
        return ListingImage.objects.filter(listing=listing)

    # takes an image multipart form data and creates a new image object
    def post(self, request, *args, **kwargs):
        images = request.FILES.getlist("images")
        listing_id = int(self.kwargs["listing_id"])
        listing = get_object_or_404(Listing, id=listing_id)
        self.check_object_permissions(request, listing)
        if not images:
            return Response(
                {"detail": "No images provided."}, status=status.HTTP_400_BAD_REQUEST
            )

        # optional ids of this listing's images that the upload replaces. they are
        # deleted in the same transaction, so a failed upload never loses the old
        # photo, and a full listing can swap a photo without exceeding the limit.
        try:
            replace_ids = {int(i) for i in request.data.getlist("replace")}
        except ValueError:
            return Response(
                {"detail": "replace must be a list of image ids."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        max_images = ListingImage.MAX_PER_LISTING
        instances = []
        try:
            with transaction.atomic():
                # lock the listing so concurrent uploads can't both pass the limit;
                # count before validating so over-limit requests skip the resize
                Listing.objects.select_for_update().get(pk=listing_id)
                replaced = list(listing.images.filter(id__in=replace_ids))
                if len(replaced) != len(replace_ids):
                    return Response(
                        {"detail": "Images to replace must belong to this listing."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                existing = listing.images.count() - len(replaced)
                if existing + len(images) > max_images:
                    return Response(
                        {"detail": f"A listing can have at most {max_images} images."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # parallel single-file uploads finish in any order, so the client
                # sends each file's position; without it, append after existing ones
                try:
                    start = int(request.data.get("order", existing))
                except ValueError:
                    return Response(
                        {"detail": "order must be an integer."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # validate every file before saving any, so a bad file can't leave
                # a partial set behind
                serializers = [
                    self.get_serializer(
                        data={"listing": listing_id, "image": img, "order": start + i}
                    )
                    for i, img in enumerate(images)
                ]
                for img_serializer in serializers:
                    img_serializer.is_valid(raise_exception=True)
                for img_serializer in serializers:
                    instance = ListingImage(**img_serializer.validated_data)
                    # Store and track the file before inserting its database row,
                    # so an insert failure can still clean up this upload.
                    instance.image.save(
                        instance.image.name, instance.image.file, save=False
                    )
                    instances.append(instance)
                    instance.save()
                # their files are removed only after commit (see delete_image_file)
                for old in replaced:
                    old.delete()
        except Exception:
            # rolled-back rows don't fire post_delete, so remove their files here.
            for instance in instances:
                try:
                    instance.image.storage.delete(instance.image.name)
                except Exception:
                    logger.exception(
                        "Failed to delete image %s while rolling back uploads "
                        "for listing %s",
                        instance.image.name,
                        listing_id,
                    )
            raise

        data = ListingImageURLSerializer(instances, many=True).data
        return Response(data, status=status.HTTP_201_CREATED)


class DeleteImage(DestroyAPIView):
    serializer_class = ListingImageSerializer
    http_method_names = ["delete"]
    permission_classes = [ListingImageOwnerPermission | IsSuperUser]
    queryset = ListingImage.objects.all()

    def destroy(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        filter = {"id": self.kwargs["image_id"]}
        obj = get_object_or_404(queryset, **filter)
        self.check_object_permissions(self.request, obj)
        self.perform_destroy(obj)
        return Response(status=status.HTTP_204_NO_CONTENT)


# TODO: We don't use the CreateModelMixin or DestroyModelMixin's functionality here.
# Think about if there's a better way
class Favorites(
    mixins.DestroyModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    serializer_class = ListingSerializer
    http_method_names = ["post", "delete"]
    permission_classes = [IsAuthenticated | IsSuperUser]
    pagination_class = PageSizeOffsetPagination

    def get_queryset(self):
        user = self.request.user
        return user.listings_favorited.all()

    def create(self, request, *args, **kwargs):
        listing_id = int(self.kwargs["listing_id"])
        favorites = request.user.listings_favorited
        if favorites.filter(id=listing_id).exists():
            return Response(
                {"liked": True, "detail": "User has already liked the listing"},
                status=status.HTTP_409_CONFLICT,
            )
        listing = get_object_or_404(Listing, id=listing_id)
        favorites.add(listing)
        return Response({"liked": True}, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        listing_id = int(self.kwargs["listing_id"])
        listing = get_object_or_404(Listing, id=listing_id)

        if listing not in request.user.listings_favorited.all():
            return Response(
                {"liked": False, "detail": "User hasn't liked the listing yet"},
                status=status.HTTP_404_NOT_FOUND,
            )

        request.user.listings_favorited.remove(listing)
        return Response({"liked": False}, status=status.HTTP_200_OK)


class Offers(viewsets.ModelViewSet):
    """
    list:
    Returns a list of all offers for the listing matching the provided ID.

    create:
    Create an offer on the listing matching the provided ID.
    User must have a verified phone number before making an offer.

    destroy:
    Delete the offer between the user and the listing matching the ID.
    """

    serializer_class = OfferSerializer
    pagination_class = PageSizeOffsetPagination

    def get_permissions(self):
        if self.action == "create":
            return [IsAuthenticated()]
        if self.action == "destroy":
            return [(OfferOwnerPermission | IsSuperUser)()]
        return [(ListingOwnerOffersPermission | IsSuperUser)()]

    def get_queryset(self):
        if Listing.objects.filter(pk=int(self.kwargs["listing_id"])).exists():
            return (
                Offer.objects.filter(listing_id=int(self.kwargs["listing_id"]))
                .select_related("user")
                .order_by("created_at", "id")
            )
        else:
            raise exceptions.NotFound("No Listing matches the given query")

    def create(self, request, *args, **kwargs):
        if not request.user.phone_number or not request.user.phone_verified:
            raise exceptions.ValidationError(
                "You must verify your phone number before making an offer"
            )
        listing = get_object_or_404(Listing, pk=self.kwargs["listing_id"])
        if listing.seller_id == request.user.id:
            raise exceptions.ValidationError(
                "You cannot make an offer on your own listing"
            )
        data = request.data.copy()
        if self.get_queryset().filter(user=self.request.user).exists():
            raise exceptions.ValidationError("Offer already exists")
        data["listing"] = int(self.kwargs["listing_id"])
        data["user"] = self.request.user.id
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            serializer.save()

            seller = serializer.instance.listing.seller
            if seller != request.user:
                notify(
                    recipient=seller,
                    notification_type=Notification.Type.OFFER_RECEIVED,
                    data={
                        "listing_id": serializer.instance.listing.id,
                        "listing_title": serializer.instance.listing.title,
                    },
                    offer=serializer.instance,
                )

        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        filter = {
            "user": self.request.user,
            "listing": int(self.kwargs["listing_id"]),
        }
        obj = get_object_or_404(queryset, **filter)
        self.check_object_permissions(self.request, obj)
        self.perform_destroy(obj)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def list(self, request, *args, **kwargs):
        listing = get_object_or_404(Listing, pk=self.kwargs["listing_id"])
        if not (request.user.is_superuser or listing.seller_id == request.user.id):
            raise exceptions.PermissionDenied(
                "Only the listing owner can view offers for this listing."
            )
        return super().list(request, *args, **kwargs)


class LockedOfferUpdate(UpdateAPIView):
    """Serialize status and detail edits against the same listing and offer."""

    queryset = Offer.objects.select_related("user", "listing__seller")
    lookup_url_kwarg = "offer_id"
    http_method_names = ["patch"]

    @transaction.atomic
    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        # Lock the parent first so two offers on the same listing cannot both
        # pass acceptance validation. Re-read the offer after obtaining the lock.
        get_object_or_404(Listing.objects.select_for_update(), pk=instance.listing_id)
        instance = get_object_or_404(
            self.get_queryset().select_for_update(of=("self",)), pk=instance.pk
        )
        self.check_object_permissions(request, instance)
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(OfferSerializer(serializer.instance).data)


class OfferStatusUpdate(LockedOfferUpdate):
    """Allow the listing seller (or superuser) to update an offer's status (PATCH)."""

    serializer_class = OfferStatusSerializer
    permission_classes = [ListingOwnerOffersPermission | IsSuperUser]


class OfferDetailsUpdate(LockedOfferUpdate):
    """Offer owner (or superuser) may PATCH offered_price and message."""

    serializer_class = OfferDetailsSerializer
    permission_classes = [OfferOwnerPermission | IsSuperUser]


class MyOfferForListing(RetrieveAPIView):
    """Return the authenticated user's offer for a given listing (GET)."""

    serializer_class = OfferSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        offer = (
            Offer.objects.select_related("user")
            .filter(
                listing_id=self.kwargs["listing_id"],
                user=self.request.user,
            )
            .first()
        )
        if offer is None:
            raise exceptions.NotFound("No offer for this listing")
        return offer


class Questions(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    list: questions on a listing. The seller sees all of them;
    everyone else sees the public ones plus the ones they asked.
    create: ask a question on someone else's listing.
    partial_update: the seller answers and/or sets is_public.
    helpful: post/delete marks/unmarks a visible question as helpful.
    """

    def get_permissions(self):
        if self.action == "partial_update":
            return [(ListingOwnerOffersPermission | IsSuperUser)()]
        return [IsAuthenticated()]

    def get_serializer_class(self):
        if self.action == "partial_update":
            return QuestionAnswerSerializer
        return QuestionSerializer

    def get_queryset(self):
        user = self.request.user
        # explicit order_by: Meta.ordering is ignored on the GROUP BY from Count
        queryset = (
            Question.objects.select_related("user", "listing")
            .annotate(
                helpful_count=Count("helpful_by", distinct=True),
                is_helpful=Exists(
                    Question.helpful_by.through.objects.filter(
                        question=OuterRef("pk"), user=user
                    )
                ),
            )
            .order_by("-created_at", "-id")
        )
        if self.action == "partial_update":
            return queryset
        if self.action == "helpful":
            if user.is_superuser:
                return queryset
            return queryset.filter(
                Q(is_public=True) | Q(user=user) | Q(listing__seller=user)
            )
        listing = get_object_or_404(Listing, pk=self.kwargs["listing_id"])
        queryset = queryset.filter(listing=listing)
        if listing.seller_id != user.id and not user.is_superuser:
            queryset = queryset.filter(Q(is_public=True) | Q(user=user))
        return queryset

    def perform_create(self, serializer):
        listing = get_object_or_404(Listing, pk=self.kwargs["listing_id"])
        if listing.seller_id == self.request.user.id:
            raise exceptions.ValidationError(
                "You cannot ask a question on your own listing"
            )
        serializer.save(listing=listing, user=self.request.user)

    def helpful(self, request, *args, **kwargs):
        question = self.get_object()
        if question.listing.seller_id == request.user.id:
            raise exceptions.PermissionDenied(
                "You cannot mark questions on your own listing as helpful"
            )
        if request.method == "POST":
            question.helpful_by.add(request.user)
        else:
            question.helpful_by.remove(request.user)
        return Response(self.get_serializer(self.get_object()).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def send_verification_code(request):
    phone_number = request.data.get("phone_number")

    if not phone_number:
        raise exceptions.ValidationError("Phone number is required")

    code = generate_verification_code()

    # unique cache key for this user + phone combination
    cache_key = f"phone_verify:{request.user.id}:{phone_number}"

    # verification code in cache with auto-expiration
    timeout = settings.PHONE_VERIFICATION_CODE_EXPIRY_MINUTES * 60
    cache.set(cache_key, code, timeout=timeout)

    try:
        send_verification_sms(phone_number, code)
    except Exception as e:
        raise exceptions.APIException(f"Failed to send SMS: {str(e)}") from e

    return Response({"success": True, "message": "Verification code sent"})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def verify_phone_code(request):
    phone_number = request.data.get("phone_number")
    code = request.data.get("code")

    if not phone_number or not code:
        raise exceptions.ValidationError("Phone number and code are required")

    cache_key = f"phone_verify:{request.user.id}:{phone_number}"
    stored_code = cache.get(cache_key)

    if not stored_code or stored_code != code:
        raise exceptions.ValidationError("Invalid or expired verification code")

    # Success! Update user's phone verification status
    request.user.phone_number = phone_number
    request.user.phone_verified = True
    request.user.phone_verified_at = timezone.now()
    request.user.save()

    cache.delete(cache_key)

    return Response(
        {
            "verified": True,
            "message": "Phone number verified successfully",
            "phone_number": str(phone_number),
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_current_user(request):
    """Get the current authenticated user's info"""
    return Response(UserSerializer(request.user).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_phone_status(request):
    user = request.user
    return Response(
        {
            "phone_number": str(user.phone_number) if user.phone_number else None,
            "phone_verified": user.phone_verified,
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def mark_notification_read(request, notification_id):
    notification = get_object_or_404(request.user.notifications, id=notification_id)
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])
    return Response(NotificationSerializer(notification).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def mark_all_notifications_read(request):
    count = request.user.notifications.filter(read_at__isnull=True).update(
        read_at=timezone.now()
    )
    return Response({"count": count})


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def delete_notification(request, notification_id):
    notification = get_object_or_404(request.user.notifications, id=notification_id)
    notification.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def unread_notification_count(request):
    count = request.user.notifications.filter(read_at__isnull=True).count()
    return Response({"count": count})
