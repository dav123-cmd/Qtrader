import unittest

from qtx_desktop.config import normalise_base_url


class ConfigTests(unittest.TestCase):
    def test_bare_local_host_gets_http(self):
        self.assertEqual(normalise_base_url("localhost:8080"), "http://localhost:8080")

    def test_bare_remote_host_gets_https(self):
        self.assertEqual(normalise_base_url("qtx.example.com"), "https://qtx.example.com")

    def test_trailing_slash_is_removed(self):
        self.assertEqual(normalise_base_url("https://qtx.example.com/"), "https://qtx.example.com")

    def test_plain_http_to_remote_host_is_refused(self):
        with self.assertRaises(ValueError):
            normalise_base_url("http://qtx.example.com")

    def test_paths_are_refused(self):
        with self.assertRaises(ValueError):
            normalise_base_url("https://qtx.example.com/admin")

    def test_empty_or_junk_is_refused(self):
        for bad in ("", "   ", "ftp://x.com"):
            with self.assertRaises(ValueError):
                normalise_base_url(bad)