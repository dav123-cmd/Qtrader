from django.contrib.auth import get_user_model
from django.test import TestCase

from paper_trading.models import PaperSettings

User = get_user_model()


class AutomationGateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="trader", email="t@example.com",
                                             password="correct-horse-battery-1")
        self.client.force_login(self.user)

    def put(self, value):
        return self.client.put("/api/paper/settings/", {"automation_enabled": value}, content_type="application/json")

    def enabled(self):
        row = PaperSettings.objects.filter(user=self.user).first()
        return bool(row and row.automation_enabled)

    def test_enabling_through_the_old_endpoint_is_refused(self):
        resp = self.put(True)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Trading Bots", resp.json()["detail"])
        self.assertFalse(self.enabled())

    def test_disabling_is_still_allowed(self):
        PaperSettings.objects.update_or_create(user=self.user, defaults={"automation_enabled": True})
        self.assertEqual(self.put(False).status_code, 200)
        self.assertFalse(self.enabled())

    def test_non_boolean_is_rejected(self):
        self.assertEqual(self.put("yes").status_code, 400)