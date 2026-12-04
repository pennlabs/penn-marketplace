from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from market.models import Category, Item, Question


User = get_user_model()


class QuestionsTest(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username="seller")
        self.asker = User.objects.create_user(username="asker")
        self.other = User.objects.create_user(username="other")
        self.item = Item.objects.create(
            seller=self.seller,
            title="Desk",
            price=50,
            category=Category.objects.create(name="Other"),
        )
        self.url = f"/market/listings/{self.item.id}/questions/"
        self.client = APIClient()

    def ask(self, user, text="Still available?"):
        self.client.force_authenticate(user)
        return self.client.post(self.url, {"question": text})

    def visible_ids(self, user):
        self.client.force_authenticate(user)
        return {q["id"] for q in self.client.get(self.url).json()}

    def test_visibility_and_answering(self):
        question_id = self.ask(self.asker).json()["id"]

        self.assertEqual(self.visible_ids(self.seller), {question_id})
        self.assertEqual(self.visible_ids(self.asker), {question_id})
        self.assertEqual(self.visible_ids(self.other), set())

        detail = f"/market/questions/{question_id}/"
        self.client.force_authenticate(self.other)
        self.assertEqual(
            self.client.patch(detail, {"is_public": True}).status_code, 403
        )
        self.client.force_authenticate(self.asker)
        self.assertEqual(self.client.patch(detail, {"answer": "x"}).status_code, 403)

        self.client.force_authenticate(self.seller)
        response = self.client.patch(detail, {"answer": "Yes!", "is_public": True})
        self.assertEqual(response.status_code, 200)
        question = Question.objects.get(pk=question_id)
        self.assertEqual(question.answer, "Yes!")
        self.assertIsNotNone(question.answered_at)
        self.assertEqual(self.visible_ids(self.other), {question_id})

    def test_helpful_toggle_respects_visibility(self):
        question_id = self.ask(self.asker).json()["id"]
        helpful = f"/market/questions/{question_id}/helpful/"

        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(helpful).status_code, 404)

        Question.objects.filter(pk=question_id).update(is_public=True)
        data = self.client.post(helpful).json()
        self.assertEqual((data["helpful_count"], data["is_helpful"]), (1, True))
        self.client.post(helpful)
        self.assertEqual(self.client.get(self.url).json()[0]["helpful_count"], 1)

        self.client.force_authenticate(self.asker)
        self.assertFalse(self.client.get(self.url).json()[0]["is_helpful"])

        self.client.force_authenticate(self.other)
        data = self.client.delete(helpful).json()
        self.assertEqual((data["helpful_count"], data["is_helpful"]), (0, False))

    def test_list_is_newest_first(self):
        first = self.ask(self.asker, "First?").json()["id"]
        second = self.ask(self.asker, "Second?").json()["id"]
        self.assertEqual(
            [q["id"] for q in self.client.get(self.url).json()], [second, first]
        )

    def test_seller_cannot_mark_own_listing_helpful(self):
        question_id = self.ask(self.asker).json()["id"]
        self.client.force_authenticate(self.seller)
        response = self.client.post(f"/market/questions/{question_id}/helpful/")
        self.assertEqual(response.status_code, 403)

    def test_asker_cannot_set_answer_or_visibility(self):
        self.client.force_authenticate(self.asker)
        self.client.post(
            self.url, {"question": "Hi", "answer": "fake", "is_public": True}
        )
        question = Question.objects.get()
        self.assertEqual((question.answer, question.is_public), ("", False))

    def test_seller_cannot_ask_on_own_listing(self):
        self.assertEqual(self.ask(self.seller).status_code, 400)
