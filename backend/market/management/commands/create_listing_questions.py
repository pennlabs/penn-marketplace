from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from market.management.commands.create_listing_offers import _seed_buyers
from market.models import Listing, Question


# Create test questions on each listing sold by USER_ID.
#  manage.py create_listing_questions <USER_ID> [--listing <LISTING_ID>]

User = get_user_model()


# (question, answer, is_public); an empty answer leaves it unanswered
SAMPLE_QUESTIONS = [
    ("Is this still available?", "Yes, it is!", True),
    ("Can you do pickup this weekend?", "Saturday afternoon works.", True),
    ("Any scratches or damage?", "A small scuff on the side, otherwise perfect.", True),
    (
        "Would you take a lower price?",
        "I could go a little lower, send an offer.",
        False,
    ),
    ("Where on campus can we meet?", "", False),
    ("How old is it?", "", False),
]


def _add_questions_to_listing(listing, buyers):
    # one question per test buyer, so skip buyers from an earlier run
    already_asked = set(listing.questions.values_list("user_id", flat=True))
    now = timezone.now()
    questions = [
        Question(
            listing=listing,
            user=buyer,
            question=question,
            answer=answer,
            is_public=is_public,
            answered_at=now if answer else None,
        )
        for buyer, (question, answer, is_public) in zip(buyers, SAMPLE_QUESTIONS)
        if buyer.id not in already_asked
    ]
    Question.objects.bulk_create(questions)
    # give public questions a varied number of "helpful" votes
    for count, question in enumerate(questions):
        if question.is_public:
            question.helpful_by.add(*buyers[:count])
    return len(questions)


class Command(BaseCommand):
    help = (
        "Create test questions (answered/unanswered, public/private) on each "
        "listing for USER_ID. Development only; safe to re-run."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "user_id",
            type=int,
            help="Seller's User.id; questions are added to all of their listings.",
        )
        parser.add_argument(
            "--listing",
            type=int,
            help="Only add questions to this listing (must belong to USER_ID).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "This command is only available in development (DEBUG=True)."
            )

        user_id = options["user_id"]
        seller = User.objects.filter(pk=user_id).first()
        if seller is None:
            raise CommandError(f"No user with id={user_id}")

        listings = Listing.objects.filter(seller=seller).order_by("id")
        if options["listing"] is not None:
            listings = listings.filter(pk=options["listing"])
        listings = list(listings)
        if not listings:
            self.stdout.write(
                self.style.WARNING(f"No matching listings for {seller.username}.")
            )
            return

        buyers = _seed_buyers()
        total = 0
        for listing in listings:
            created = _add_questions_to_listing(listing, buyers)
            total += created
            self.stdout.write(
                f"  listing id={listing.id} {listing.title!r}: +{created} new"
            )

        self.stdout.write(self.style.SUCCESS(f"\nDone! Created {total} questions."))
