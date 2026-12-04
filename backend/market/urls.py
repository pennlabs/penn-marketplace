from django.urls import path
from rest_framework import routers

from market.views import (
    CreateImages,
    DeleteImage,
    Favorites,
    Listings,
    MyOfferForListing,
    NotificationsList,
    OfferDetailsUpdate,
    Offers,
    OffersMade,
    OffersReceived,
    OfferStatusUpdate,
    Questions,
    Tags,
    UserFavorites,
    delete_notification,
    get_current_user,
    get_phone_status,
    mark_all_notifications_read,
    mark_notification_read,
    send_verification_code,
    unread_notification_count,
    verify_phone_code,
)


app_name = "market"

router = routers.DefaultRouter()
router.register(r"listings", Listings, basename="listings")

additional_urls = [
    # Current user
    path("user/me/", get_current_user, name="current-user"),
    # List of all amenities
    path("tags/", Tags.as_view(), name="tags"),
    # All favorites for user
    path("favorites/", UserFavorites.as_view(), name="user-favorites"),
    # All offers made by user
    path("offers/made/", OffersMade.as_view(), name="offers-made"),
    # All offers for an listing owned by user
    path("offers/received/", OffersReceived.as_view(), name="offers-received"),
    # Notifications
    path("notifications/", NotificationsList.as_view(), name="notifications"),
    path(
        "notifications/<int:notification_id>/read/",
        mark_notification_read,
        name="mark-notification-read",
    ),
    path(
        "notifications/read-all/",
        mark_all_notifications_read,
        name="mark-all-notifications-read",
    ),
    path(
        "notifications/unread-count/",
        unread_notification_count,
        name="unread-notification-count",
    ),
    path(
        "notifications/<int:notification_id>/",
        delete_notification,
        name="delete-notification",
    ),
    # Favorites
    # post: add a listing to the user's favorites
    # delete: remove a listing from the user's favorites
    path(
        "listings/<listing_id>/favorites/",
        Favorites.as_view({"post": "create", "delete": "destroy"}),
    ),
    # Offers
    # get: list all offers for an listing
    # post: create an offer for an listing
    # delete: delete an offer for an listing
    path(
        "listings/<int:listing_id>/offers/",
        Offers.as_view({"get": "list", "post": "create", "delete": "destroy"}),
    ),
    # Current user's offer for an individual listing
    # (Returns 404 when the user has no offer for that listing.)
    path(
        "listings/<int:listing_id>/offers/mine/",
        MyOfferForListing.as_view(),
        name="offers-mine",
    ),
    # Update offer status only (PATCH; listing seller or superuser)
    path(
        "offers/<int:offer_id>/status/",
        OfferStatusUpdate.as_view(),
        name="offer-status",
    ),
    # Update offer offered_price + message (PATCH; offer owner or superuser)
    path(
        "offers/<int:offer_id>/details/",
        OfferDetailsUpdate.as_view(),
        name="offer-details",
    ),
    # Questions
    # get: questions visible to the user; post: ask a question
    path(
        "listings/<int:listing_id>/questions/",
        Questions.as_view({"get": "list", "post": "create"}),
        name="listing-questions",
    ),
    # patch: seller answers a question and/or makes it public
    path(
        "questions/<int:pk>/",
        Questions.as_view({"patch": "partial_update"}),
        name="question-detail",
    ),
    # post: mark a question as helpful; delete: unmark it
    path(
        "questions/<int:pk>/helpful/",
        Questions.as_view({"post": "helpful", "delete": "helpful"}),
        name="question-helpful",
    ),
    # Image Creation
    path("listings/<listing_id>/images/", CreateImages.as_view()),
    # Image Deletion
    path("listings/images/<image_id>/", DeleteImage.as_view()),
    # Phone verification
    path("phone/status/", get_phone_status, name="phone-status"),
    path("phone/send-code/", send_verification_code, name="send-verification-code"),
    path("phone/verify-code/", verify_phone_code, name="verify-phone-code"),
]

urlpatterns = router.urls + additional_urls
