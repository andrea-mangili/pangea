"""Tests for deep-study research_fetch.py (migration 0012). No network: fake opener."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / ".claude" / "skills" / "deep-study" / "scripts"))

import research_fetch as rf  # noqa: E402

KEY = "fc-SECRET-123456"
ENV = {"FIRECRAWL_API_KEY": KEY, "TAVILY_API_KEY": "tv-SECRET-abcdef", "EXA_API_KEY": "exa-SECRET-zzzzzz"}


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Opener:
    def __init__(self, payload=None, error=None):
        self.payload, self.error, self.requests = payload or {}, error, []

    def __call__(self, req, *, timeout):   # keyword-only, like the real urlopen's timeout
        self.requests.append(req)
        if self.error:
            raise self.error
        return FakeResp(json.dumps(self.payload).encode("utf-8"))


def run(argv, env=ENV, opener=None):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = rf.run(argv, env=env, opener=opener or Opener())
    return code, json.loads(buf.getvalue()), buf.getvalue()


class TestResearchFetch(unittest.TestCase):
    def test_check_reports_presence_not_values(self):
        # `check` stats ROOT/.env; point it at a temp dir so the test never
        # touches the real file (read-denied under the Bash sandbox).
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rf, "ROOT", Path(tmp)):
            code, out, raw = run(["check"])
        self.assertEqual(code, 0)
        self.assertEqual(out["providers"], {"firecrawl": True, "tavily": True, "exa": True, "openalex": True})
        self.assertNotIn("SECRET", raw)

    def test_firecrawl_scrape_contract(self):
        op = Opener({"success": True, "data": {"markdown": "# Hello\nbody",
                                                "metadata": {"title": "T", "statusCode": 200, "sourceURL": "https://a.example/x"}}})
        code, out, _ = run(["scrape", "https://a.example/x"], opener=op)
        self.assertEqual(code, 0)
        self.assertEqual(out["result"]["text"], "# Hello\nbody")
        self.assertEqual(out["result"]["status_code"], 200)
        req = op.requests[0]
        self.assertEqual(req.full_url, "https://api.firecrawl.dev/v2/scrape")
        self.assertEqual(req.get_header("Authorization"), f"Bearer {KEY}")
        self.assertEqual(json.loads(req.data)["formats"], ["markdown"])

    def test_search_providers_fixed_hosts(self):
        cases = {"tavily": ("https://api.tavily.com/search", {"results": [{"url": "u", "raw_content": "r"}]}),
                 "exa": ("https://api.exa.ai/search", {"results": [{"url": "u", "text": "t"}]}),
                 "firecrawl": ("https://api.firecrawl.dev/v2/search", {"data": {"web": [{"url": "u"}]}}),
                 "openalex": ("https://api.openalex.org/works?", {"results": [{"id": "W1", "display_name": "P"}]})}
        for provider, (url, payload) in cases.items():
            with self.subTest(provider=provider):
                op = Opener(payload)
                code, out, _ = run(["search", "memory for agents", "--provider", provider], opener=op)
                self.assertEqual(code, 0)
                self.assertEqual(len(out["results"]), 1)
                self.assertTrue(op.requests[0].full_url.startswith(url))

    def test_truncation_and_hash(self):
        op = Opener({"data": {"markdown": "x" * 50, "metadata": {}}})
        _, out, _ = run(["scrape", "https://a.example/", "--max-chars", "10"], opener=op)
        self.assertEqual(out["result"]["chars"], 50)
        self.assertTrue(out["result"]["truncated"])
        self.assertEqual(len(out["result"]["text"]), 10)
        self.assertEqual(len(out["result"]["text_sha256"]), 64)

    def test_find_returns_passages_not_head(self):
        text = "head " * 200 + "the 432 status means plan limit exceeded " + "tail " * 200
        op = Opener({"data": {"markdown": text, "metadata": {}}})
        _, out, _ = run(["scrape", "https://a.example/", "--find", "432"], opener=op)
        res = out["result"]
        self.assertNotIn("text", res)
        self.assertEqual(len(res["passages"]), 1)
        self.assertIn("432 status means plan limit", res["passages"][0])
        self.assertLess(len(res["passages"][0]), 700)
        _, out, _ = run(["scrape", "https://a.example/"], opener=Opener({"data": {"markdown": "abc"}}))
        self.assertEqual(out["result"]["text"], "abc")        # FIND reset between runs

    def test_missing_key_is_usage_error(self):
        code, out, _ = run(["search", "q", "--provider", "tavily"], env={})
        self.assertEqual(code, 2)
        self.assertIn("TAVILY_API_KEY", out["error"])

    def test_openalex_works_without_key(self):
        op = Opener({"results": []})
        code, _, _ = run(["search", "q", "--provider", "openalex"], env={}, opener=op)
        self.assertEqual(code, 0)
        self.assertIsNone(op.requests[0].get_header("Authorization"))

    def test_openalex_never_sends_an_email(self):
        # {{OWNER}}'s rule: no personal details (e-mail) in requests to outside services.
        op = Opener({"results": []})
        mail = "owner@example.invalid"
        code, _, _ = run(["search", "q", "--provider", "openalex"],
                         env={"OPENALEX_MAILTO": mail}, opener=op)
        self.assertEqual(code, 0)
        req = op.requests[0]
        self.assertNotIn("mailto", req.full_url)
        self.assertNotIn(mail, req.full_url)
        self.assertNotIn(mail, " ".join(str(v) for v in req.header_items()))

    def test_env_template_has_no_email_field(self):
        from research_fetch import ENV_TEMPLATE
        self.assertNotIn("MAILTO", ENV_TEMPLATE)

    def test_non_http_url_refused(self):
        code, out, _ = run(["scrape", "file:///etc/passwd"])
        self.assertEqual(code, 2)

    def test_errors_never_leak_keys(self):
        err = urllib.error.URLError(f"boom {KEY}")
        code, out, raw = run(["scrape", "https://a.example/"], opener=Opener(error=err))
        self.assertEqual(code, 1)
        self.assertNotIn(KEY, raw)
        self.assertIn("[redacted]", raw)

    def test_http_error_reports_host_only(self):
        err = urllib.error.HTTPError("https://api.tavily.com/search", 401, "Unauthorized", {}, None)
        code, out, _ = run(["search", "q", "--provider", "tavily"], opener=Opener(error=err))
        self.assertEqual(code, 1)
        self.assertEqual(out["error"], "HTTP 401 from api.tavily.com")

    def test_init_env_creates_placeholders_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "keys.txt"
            self.assertTrue(rf.init_env(p))
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertEqual(rf.load_env(p), {})          # placeholders only, no values
            p.write_text("EXA_API_KEY=real\n", encoding="utf-8")
            self.assertFalse(rf.init_env(p))
            self.assertEqual(rf.load_env(p), {"EXA_API_KEY": "real"})

    def test_load_env_parsing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "keys.txt"      # a real .env is unreadable in the sandbox, by design
            p.write_text("# c\nexport EXA_API_KEY='abc'\nTAVILY_API_KEY=\nX=1=2\n", encoding="utf-8")
            self.assertEqual(rf.load_env(p), {"EXA_API_KEY": "abc", "X": "1=2"})


if __name__ == "__main__":
    unittest.main()
