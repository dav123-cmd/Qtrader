from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class BotsWiringTests(SimpleTestCase):
    def test_bots_page_can_start_a_scan(self):
        text = (Path(settings.BASE_DIR) / "static" / "js" / "bots.js").read_text(encoding="utf-8")
        self.assertIn("/api/scanner/run/", text)
        self.assertIn("Run scan now", text)