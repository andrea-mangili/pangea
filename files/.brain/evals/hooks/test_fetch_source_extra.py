"""Extra tests for fetch_source.fetch_curl (learn-064), written from the requirement."""
import importlib.util
import subprocess
import unittest
from unittest import mock

from test_fetch_source import BODY, FETCH, Handler, FetchCase


def load():
    spec = importlib.util.spec_from_file_location("fetch_source_under_test", FETCH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestCurlExtra(FetchCase):
    CUT = (200, {"Content-Type": "text/markdown", "X-Test-Chunked-Cut": "1"}, BODY[:40])
    OK = (200, {"Content-Type": "text/markdown"}, BODY)

    def test_extra_body_exactly_at_cap_is_accepted(self):
        Handler.routes["/docs/routines.md"] = [self.CUT, self.OK]
        rc, out = self.fetch(None, "--dry-run", "--max-bytes", str(len(BODY)))
        self.assertEqual((rc, out.get("bytes")), (0, len(BODY)), out)
        self.assertEqual(Handler.hits["/docs/routines.md"], 2)

    def test_extra_over_cap_is_not_retried_and_names_max_bytes(self):
        Handler.routes["/docs/routines.md"] = [self.CUT, self.OK]
        rc, out = self.fetch(None, "--dry-run", "--max-bytes", str(len(BODY) - 1))
        self.assertEqual(rc, 5, out)
        self.assertIn("max-bytes", out["reason"])
        self.assertEqual(Handler.hits["/docs/routines.md"], 2)  # exactly one curl GET, no retry

    def test_extra_http_error_names_code_and_is_not_retried(self):
        Handler.routes["/docs/routines.md"] = [self.CUT, (404, {}, b"nf")]
        rc, out = self.fetch(None, "--dry-run")
        self.assertEqual(rc, 5, out)
        self.assertIn("HTTP 404", out["reason"])
        self.assertEqual(Handler.hits["/docs/routines.md"], 2)

    def test_extra_no_curl_stops_5(self):
        fs = load()
        with mock.patch.object(fs.shutil, "which", return_value=None):
            with self.assertRaises(fs.Stop) as cm:
                fs.fetch_curl("https://example.org/x", 1000)
        self.assertEqual(cm.exception.code, 5)
        self.assertTrue(cm.exception.reason.startswith("fetch failed"))
        self.assertIn("curl not found", cm.exception.reason)

    def test_extra_curl_timeout_and_oserror_stop_5_retryable(self):
        fs = load()
        seen = {}

        def boom(cmd, **kw):
            seen["timeout"] = kw.get("timeout")
            raise subprocess.TimeoutExpired(cmd, 1)
        with mock.patch.object(fs.subprocess, "run", side_effect=boom):
            with self.assertRaises(fs.Stop) as cm:
                fs.fetch_curl("https://example.org/x", 1000)
        self.assertEqual(cm.exception.code, 5)
        self.assertTrue(cm.exception.reason.startswith("fetch failed"))
        self.assertGreater(seen["timeout"], fs.TIMEOUT)  # outlasts curl's own --max-time
        with mock.patch.object(fs.subprocess, "run", side_effect=PermissionError("x")):
            with self.assertRaises(fs.Stop) as cm:
                fs.fetch_curl("https://example.org/x", 1000)
        self.assertEqual(cm.exception.code, 5)
        self.assertTrue(cm.exception.reason.startswith("fetch failed"))
        self.assertIn("PermissionError", cm.exception.reason)


if __name__ == "__main__":
    unittest.main()
