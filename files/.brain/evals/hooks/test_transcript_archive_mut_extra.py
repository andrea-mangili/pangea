"""Round-2 extra tests for transcript-archive.py (R4.5 + R2.1 together), written from the requirement.
New class; the locked Acceptance* classes are not edited. Synthetic data only.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_transcript_archive import AcceptanceTranscriptArchiveTests as _Base  # noqa: E402


class TranscriptArchiveMutExtraTests(_Base):

    def hook_error_rows(self):
        d = self.b.root / ".brain" / "runtime.nosync" / "hook-errors"
        rows = []
        for f in sorted(d.glob("*.jsonl")) if d.is_dir() else []:
            rows += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
        return rows

    # R4.5 + the hook contract: when usage and archiving both warn, stdout is ONE JSON object carrying both
    def test_usage_and_archive_warnings_share_one_json_object(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        runtime = self.b.root / ".brain" / "runtime.nosync"
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / "usage").write_text("a file where the folder should be", encoding="utf-8")
        cur = self.mk(self.folder / "cur.jsonl")
        os.chmod(cur, 0)
        self.addCleanup(os.chmod, cur, 0o644)
        self.mk(self.folder / "sib.jsonl", "ok\n", age=5000)
        rc, out, err = self.run_hook(cur)
        self.assertEqual(rc, 0, err)
        msg = json.loads(out)  # raises if stdout holds more than one JSON object
        self.assertEqual(list(msg), ["systemMessage"])
        text = msg["systemMessage"]
        self.assertRegex(text, r"⚠️ brain usage: errore interno \(\w+\)\.")
        self.assertIn("⚠️ brain transcripts: 1 file non archiviati.", text)
        # each warning still reaches the hook-error log (R2.1: the hook is the word after "⚠️ brain ")
        hooks = sorted(r["hook"] for r in self.hook_error_rows())
        self.assertEqual(hooks, ["transcripts", "usage"])
        for r in self.hook_error_rows():
            self.assertTrue(r["message"].startswith("⚠️ brain " + r["hook"] + ":"), r)
        self.assertEqual(self.archived(), ["sib.jsonl"])

    # R4.5: a lone usage warning is also one JSON object and logged once
    def test_usage_warning_alone_is_one_object_and_logged_once(self):
        runtime = self.b.root / ".brain" / "runtime.nosync"
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / "usage").write_text("a file where the folder should be", encoding="utf-8")
        cur = self.mk(self.folder / "cur.jsonl", '{"message": {"id": "a", "model": "m", "usage": {"input_tokens": 1}}}\n')
        rc, out, err = self.run_hook(cur)
        self.assertEqual(rc, 0, err)
        msg = json.loads(out)
        self.assertRegex(msg["systemMessage"], r"^⚠️ brain usage: errore interno \(\w+\)\.$")
        self.assertEqual([r["hook"] for r in self.hook_error_rows()], ["usage"])
        self.assertEqual(self.archived(), ["cur.jsonl"])


for _n in dir(_Base):
    if _n.startswith("test_"):
        setattr(TranscriptArchiveMutExtraTests, _n, None)
del _Base, _n

if __name__ == "__main__":
    unittest.main()
