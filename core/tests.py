import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import OperationalError
from django.db.models.query import QuerySet
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from . import views
from .models import Media, UserMediaList

PASSWORD = "S3cure-pass-123"


class BaseTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", "alice@example.com", PASSWORD)
        cls.bob = User.objects.create_user("bob", "bob@example.com", PASSWORD)
        cls.media = Media.objects.create(
            title="Inception", media_type=Media.MOVIE, release_year=2010, external_id=1
        )

    def post_list(self, status, score="", media=None):
        media = media or self.media
        return self.client.post(
            reverse("update_list", args=[media.pk]), {"status": status, "score": score}
        )


class RatingRuleTests(BaseTestCase):
    def setUp(self):
        self.client.login(username="alice", password=PASSWORD)

    def test_score_is_saved_when_finished(self):
        self.post_list("finished", "8")
        entry = UserMediaList.objects.get(user=self.alice, media=self.media)
        self.assertEqual(entry.score, 8)

    def test_score_is_discarded_when_not_finished(self):
        self.post_list("watching", "8")
        entry = UserMediaList.objects.get(user=self.alice, media=self.media)
        self.assertEqual(entry.status, "watching")
        self.assertIsNone(entry.score)

    def test_changing_away_from_finished_clears_score(self):
        self.post_list("finished", "9")
        self.post_list("plan", "9")
        entry = UserMediaList.objects.get(user=self.alice, media=self.media)
        self.assertIsNone(entry.score)

    def test_out_of_range_score_is_ignored(self):
        self.post_list("finished", "11")
        entry = UserMediaList.objects.get(user=self.alice, media=self.media)
        self.assertIsNone(entry.score)

    def test_invalid_status_is_rejected(self):
        self.post_list("hacked", "5")
        self.assertFalse(UserMediaList.objects.exists())

    def test_one_entry_per_user_and_title(self):
        self.post_list("watching")
        self.post_list("finished", "7")
        self.assertEqual(UserMediaList.objects.filter(user=self.alice).count(), 1)

    def test_user_cannot_change_another_users_entry(self):
        UserMediaList.objects.create(user=self.bob, media=self.media, status="finished", score=9)
        self.post_list("finished", "2")
        self.assertEqual(UserMediaList.objects.get(user=self.bob).score, 9)
        self.assertEqual(UserMediaList.objects.get(user=self.alice).score, 2)

    def test_get_request_is_not_allowed(self):
        response = self.client.get(reverse("update_list", args=[self.media.pk]))
        self.assertEqual(response.status_code, 405)


class AuthorizationTests(BaseTestCase):
    def test_anonymous_user_is_redirected_to_login(self):
        response = self.post_list("finished", "8")
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])
        self.assertFalse(UserMediaList.objects.exists())

    def test_csrf_token_is_required(self):
        client = Client(enforce_csrf_checks=True)
        client.login(username="alice", password=PASSWORD)
        response = client.post(
            reverse("update_list", args=[self.media.pk]), {"status": "finished", "score": "8"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(UserMediaList.objects.exists())


class InputSecurityTests(BaseTestCase):
    def test_xss_in_search_is_escaped(self):
        payload = "<script>alert(document.cookie)</script>"
        response = self.client.get(reverse("media_list"), {"q": payload})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, payload)
        self.assertContains(response, "&lt;script&gt;")

    def test_sql_injection_string_is_harmless(self):
        payload = "' OR '1'='1; DROP TABLE users;--"
        response = self.client.get(reverse("media_list"), {"q": payload})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Media.objects.count(), 1)
        self.assertEqual(User.objects.count(), 2)

    def test_register_rejects_script_in_username(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "<script>alert(1)</script>",
                "email": "x@example.com",
                "password1": PASSWORD,
                "password2": PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.count(), 2)

    def test_password_is_stored_hashed(self):
        stored = self.alice.password
        self.assertNotIn(PASSWORD, stored)
        self.assertTrue(stored.startswith(("argon2", "pbkdf2_sha256")))


class PrivacyTests(BaseTestCase):
    def setUp(self):
        self.client.login(username="alice", password=PASSWORD)

    def test_public_profile_hides_email(self):
        response = self.client.get(reverse("public_profile", kwargs={"username": "bob"}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "bob@example.com")

    def test_unknown_profile_returns_404(self):
        response = self.client.get(reverse("public_profile", kwargs={"username": "nobody"}))
        self.assertEqual(response.status_code, 404)

    def test_members_page_lists_members(self):
        response = self.client.get(reverse("members"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "bob")

    def test_export_contains_only_own_data(self):
        UserMediaList.objects.create(user=self.alice, media=self.media, status="finished", score=8)
        other = Media.objects.create(title="Dark", media_type=Media.TV, external_id=2)
        UserMediaList.objects.create(user=self.bob, media=other, status="watching")
        data = json.loads(self.client.get(reverse("export_data")).content)
        self.assertEqual(data["username"], "alice")
        self.assertEqual([item["title"] for item in data["list"]], ["Inception"])

    def test_delete_account_removes_user_and_list(self):
        UserMediaList.objects.create(user=self.alice, media=self.media, status="finished", score=8)
        UserMediaList.objects.create(user=self.bob, media=self.media, status="plan")
        response = self.client.post(reverse("delete_account"))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(username="alice").exists())
        self.assertEqual(UserMediaList.objects.count(), 1)
        self.assertTrue(User.objects.filter(username="bob").exists())

    def test_delete_account_requires_post(self):
        response = self.client.get(reverse("delete_account"))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(User.objects.filter(username="alice").exists())


class SafetyTests(BaseTestCase):
    def test_error_page_is_standalone_and_friendly(self):
        response = views.server_error(RequestFactory().get("/"))
        self.assertEqual(response.status_code, 500)
        self.assertContains(response, "temporarily unavailable", status_code=500)
        self.assertNotContains(response, "Traceback", status_code=500)

    def test_database_failure_is_caught_logged_and_saves_nothing(self):
        self.client.force_login(self.alice)
        with patch.object(QuerySet, "update_or_create", side_effect=OperationalError("db down")):
            with self.assertLogs("core.views", level="ERROR") as logs:
                response = self.client.post(
                    reverse("update_list", args=[self.media.pk]),
                    {"status": "finished", "score": "8"},
                )
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, "temporarily unavailable", status_code=503)
        self.assertNotContains(response, "OperationalError", status_code=503)
        self.assertIn(f"user_id={self.alice.id}", logs.output[0])
        self.assertNotIn("alice@example.com", logs.output[0])
        self.assertFalse(UserMediaList.objects.exists())
 
    def test_unhandled_error_still_gets_the_friendly_page(self):
        client = Client(raise_request_exception=False)
        client.force_login(self.alice)
        with patch.object(QuerySet, "get", side_effect=RuntimeError("boom")):
            with self.assertLogs("django.request", level="ERROR"):
                response = client.get(reverse("media_list"))
        self.assertEqual(response.status_code, 500)
        self.assertContains(response, "temporarily unavailable", status_code=500)