"""Acceptance tests for rule R4 (usage ledger at session end), task usage-ledger.

Requirement: projects/brain-system/evals-observability/requirement.md, section
"P6. Tokens per session", rule R4 (R4.1-R4.6).

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_usage_ledger.py -v
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, BrainTestCase  # noqa: E402


class AcceptanceUsageLedgerTests(BrainTestCase):
    HOOK = "transcript-archive.py"
    SID = "sess-usage-1"
    FIELDS = {"input", "output", "cache_read", "cache_write", "turns"}
    TOP = {"at", "session_id", "models", "subagents", "status"}

    # ---- helpers -------------------------------------------------------

    def setUp(self):
        super().setUp()
        self.ext = Path(tempfile.mkdtemp(prefix="usage-ext-")).resolve()
        self.addCleanup(shutil.rmtree, self.ext, True)
        self.folder = self.ext / "project-folder"
        self.folder.mkdir()
        self.runtime = self.b.root / ".brain" / "runtime.nosync"

    def set_cfg(self, key, value):
        """Set (value) or remove (None) a top-level key of the brain config."""
        p = self.b.root / ".brain" / "config.md"
        t = p.read_text(encoding="utf-8")
        m = re.search(r"(```json brain-config\n)(.*?)(\n```)", t, re.S)
        conf = json.loads(m.group(2))
        conf.pop(key, None)
        if value is not None:
            conf[key] = value
        p.write_text(t[:m.start(2)] + json.dumps(conf, indent=2) + t[m.end(2):], encoding="utf-8")

    def tpath(self, sid=None):
        return self.folder / ((sid or self.SID) + ".jsonl")

    def sub_dir(self, sid=None):
        return self.folder / (sid or self.SID) / "subagents"

    def msg(self, mid, model, i=0, o=0, cr=0, cw=0):
        message = {"model": model, "usage": {
            "input_tokens": i, "output_tokens": o,
            "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}}
        if mid is not None:
            message["id"] = mid
        return json.dumps({"type": "assistant", "message": message})

    def write_lines(self, path, lines):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def run_hook(self, transcript, sid=None, extra_env=None):
        payload = {"session_id": sid or self.SID, "hook_event_name": "SessionEnd",
                   "reason": "exit", "cwd": str(self.b.root)}
        if transcript is not None:
            payload["transcript_path"] = str(transcript)
        env = self.b.env()
        env.pop("BRAIN_TEST_NOW", None)
        env.pop("CLAUDE_CODE_REMOTE", None)
        env.update(extra_env or {})
        p = subprocess.run([PY, str(self.b.root / ".claude" / "hooks" / self.HOOK)],
                           input=json.dumps(payload), capture_output=True, text=True,
                           env=env, timeout=60)
        return p.returncode, p.stdout, p.stderr

    def ledger_files(self):
        d = self.runtime / "usage"
        return sorted(d.glob("*.jsonl")) if d.is_dir() else []

    def ledger(self):
        out = []
        for f in self.ledger_files():
            for ln in f.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    out.append(json.loads(ln))
        return out

    def one(self, transcript, **kw):
        rc, out, err = self.run_hook(transcript, **kw)
        self.assertEqual(rc, 0, err)
        rows = self.ledger()
        self.assertEqual(len(rows), 1, (rows, out, err))
        return rows[0]

    def totals(self, **kw):
        base = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "turns": 0}
        base.update(kw)
        return base

    def oracle(self, files):
        """Expected `models` from the raw lines of several files, written from R4.2/R4.3."""
        models = {}
        for lines in files:
            seen = set()
            for raw in lines:
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(obj, dict) or not isinstance(obj.get("message"), dict):
                    continue
                m = obj["message"]
                if not isinstance(m.get("usage"), dict):
                    continue
                mid = m.get("id")
                if mid is not None:
                    if mid in seen:
                        continue
                    seen.add(mid)
                u = m["usage"]

                def n(k):
                    v = u.get(k)
                    return v if type(v) is int else 0
                model = m.get("model")
                if not isinstance(model, str):
                    model = "unknown"
                t = models.setdefault(model[:80], self.totals())
                t["input"] += n("input_tokens")
                t["output"] += n("output_tokens")
                t["cache_read"] += n("cache_read_input_tokens")
                t["cache_write"] += n("cache_creation_input_tokens")
                t["turns"] += 1
        return models

    def gen_lines(self, rng, count):
        models = ["model-a", "model-b", "model-c"]
        ids = ["id%d" % k for k in range(6)]
        weird = ["12", 2.5, None, [1], {"x": 1}, "abc"]
        out = []
        for _ in range(count):
            kind = rng.randrange(9)
            model = rng.choice(models)
            if kind == 0:
                out.append(self.msg(rng.choice(ids), model, rng.randrange(500), rng.randrange(500),
                                    rng.randrange(500), rng.randrange(500)))
            elif kind == 1:
                out.append(self.msg(None, model, rng.randrange(500), rng.randrange(500),
                                    rng.randrange(500), rng.randrange(500)))
            elif kind == 2:
                out.append(rng.choice(["{not json", "", "   ", "}{", '{"message": {"usage"']))
            elif kind == 3:
                out.append(rng.choice(["[1, 2]", "42", '"text"', "null"]))
            elif kind == 4:
                out.append(json.dumps({"message": rng.choice(["x", 5, None, [1]])}))
            elif kind == 5:
                out.append(json.dumps({"message": {"id": rng.choice(ids), "model": model,
                                                   "usage": rng.choice([5, "u", None, [1]])}}))
            elif kind == 6:
                u = {k: rng.choice(weird) for k in ("input_tokens", "output_tokens")}
                u["cache_read_input_tokens"] = rng.randrange(50)
                out.append(json.dumps({"message": {"id": rng.choice(ids), "model": model, "usage": u}}))
            elif kind == 7:
                u = {"output_tokens": rng.randrange(300)}
                out.append(json.dumps({"message": {"model": model, "usage": u}}))
            else:
                out.append(json.dumps({"message": {"id": rng.choice(ids),
                                                   "usage": {"input_tokens": rng.randrange(90)}}}))
        return out

    # ---- R4.1 ----------------------------------------------------------

    def test_ledger_line_shape_and_totals(self):
        """R4.1: breaks if the hook writes no usage line, wrong field names, extra keys, or wrong sums/turns."""
        t = self.write_lines(self.tpath(), [
            self.msg("m1", "model-a", 10, 20, 30, 40),
            self.msg("m2", "model-a", 1, 2, 3, 4),
            self.msg("m3", "model-b", 100, 200, 300, 400)])
        row = self.one(t)
        self.assertEqual(set(row), self.TOP)
        self.assertEqual(row["session_id"], self.SID)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["subagents"], 0)
        datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
        self.assertEqual(row["models"], {
            "model-a": {"input": 11, "output": 22, "cache_read": 33, "cache_write": 44, "turns": 2},
            "model-b": {"input": 100, "output": 200, "cache_read": 300, "cache_write": 400, "turns": 1}})

    def test_file_is_monthly_and_private_and_appends(self):
        """R4.1: breaks if the file is not <runtime>/usage/YYYY-MM.jsonl, is not mode 0600, or a second session overwrites the first."""
        t1 = self.write_lines(self.tpath("s-one"), [self.msg("a", "m", 1)])
        t2 = self.write_lines(self.tpath("s-two"), [self.msg("b", "m", 2)])
        self.run_hook(t1, sid="s-one")
        self.run_hook(t2, sid="s-two")
        files = self.ledger_files()
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0].name, r"^\d{4}-\d{2}\.jsonl$")
        self.assertEqual(os.stat(files[0]).st_mode & 0o777, 0o600)
        self.assertEqual([r["session_id"] for r in self.ledger()], ["s-one", "s-two"])

    def test_subagent_files_are_added_and_counted(self):
        """R4.1/R4.2: breaks if subagents/*.jsonl are not read, not added into the same models totals, or `subagents` is wrong."""
        t = self.write_lines(self.tpath(), [self.msg("m1", "model-a", 1, 1, 1, 1)])
        sd = self.sub_dir()
        self.write_lines(sd / "agent-1.jsonl", [self.msg("s1", "model-a", 10, 10, 10, 10),
                                                self.msg("s2", "model-b", 5, 6, 7, 8)])
        self.write_lines(sd / "agent-2.jsonl", [self.msg("s3", "model-b", 1, 1, 1, 1)])
        row = self.one(t)
        self.assertEqual(row["subagents"], 2)
        self.assertEqual(row["models"], {
            "model-a": {"input": 11, "output": 11, "cache_read": 11, "cache_write": 11, "turns": 2},
            "model-b": {"input": 6, "output": 7, "cache_read": 8, "cache_write": 9, "turns": 2}})

    def test_only_jsonl_files_of_own_session_folder_are_read(self):
        """R4.1: breaks if non-.jsonl files or another session's subagents folder are read or counted."""
        t = self.write_lines(self.tpath(), [self.msg("m1", "model-a", 1)])
        sd = self.sub_dir()
        self.write_lines(sd / "agent-1.jsonl", [self.msg("s1", "model-a", 10)])
        (sd / "notes.txt").write_text(self.msg("x1", "model-a", 1000) + "\n", encoding="utf-8")
        self.write_lines(self.sub_dir("other-session") / "agent-9.jsonl", [self.msg("o1", "model-a", 5000)])
        row = self.one(t)
        self.assertEqual(row["subagents"], 1)
        self.assertEqual(row["models"], {"model-a": self.totals(input=11, turns=2)})

    # ---- R4.2 ----------------------------------------------------------

    def test_rule_over_random_noisy_transcripts(self):
        """R4.2/R4.3: breaks if any counting rule differs from the spec (skipping, 0 for bad values, unknown model, dedupe, turns)."""
        for seed in range(12):
            rng = random.Random(seed)
            self.setUp()
            main = self.gen_lines(rng, rng.randrange(5, 60))
            subs = [self.gen_lines(rng, rng.randrange(0, 25)) for _ in range(rng.randrange(0, 4))]
            t = self.write_lines(self.tpath(), main)
            for k, lines in enumerate(subs):
                self.write_lines(self.sub_dir() / ("agent-%d.jsonl" % k), lines)
            rc, out, err = self.run_hook(t)
            self.assertEqual(rc, 0, err)
            rows = self.ledger()
            self.assertEqual(len(rows), 1, seed)
            expected = self.oracle([main] + subs)
            self.assertEqual(rows[0]["models"], expected, "seed %d" % seed)
            self.assertEqual(rows[0]["subagents"], len(subs), "seed %d" % seed)
            self.assertEqual(rows[0]["status"], "ok" if expected else "no-usage", "seed %d" % seed)

    def test_invalid_and_non_object_lines_are_skipped(self):
        """R4.2: breaks if a bad JSON line, a non-object line, or a line without a usage object aborts the run or is counted."""
        t = self.write_lines(self.tpath(), [
            "{broken", "[1,2,3]", "7", "", '{"message": "text"}',
            '{"message": {"id": "q", "model": "m", "usage": 3}}',
            self.msg("ok1", "m", 4, 5, 6, 7)])
        row = self.one(t)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["models"], {"m": {"input": 4, "output": 5, "cache_read": 6,
                                                 "cache_write": 7, "turns": 1}})

    def test_missing_and_non_integer_tokens_are_zero_but_line_counts(self):
        """R4.2: breaks if a missing/non-integer field is not 0, or such a line is dropped instead of counted as a turn."""
        t = self.write_lines(self.tpath(), [
            json.dumps({"message": {"id": "a", "model": "m", "usage": {}}}),
            json.dumps({"message": {"id": "b", "model": "m", "usage": {
                "input_tokens": "12", "output_tokens": 2.5, "cache_read_input_tokens": None,
                "cache_creation_input_tokens": [3]}}}),
            json.dumps({"message": {"id": "c", "model": "m", "usage": {"output_tokens": 9}}})])
        row = self.one(t)
        self.assertEqual(row["models"], {"m": self.totals(output=9, turns=3)})

    def test_missing_model_is_unknown(self):
        """R4.2: breaks if a line without message.model is dropped or grouped under another key than "unknown"."""
        t = self.write_lines(self.tpath(), [
            json.dumps({"message": {"id": "a", "usage": {"input_tokens": 3}}}),
            json.dumps({"message": {"id": "b", "usage": {"input_tokens": 4}}})])
        row = self.one(t)
        self.assertEqual(row["models"], {"unknown": self.totals(input=7, turns=2)})

    # ---- R4.3 ----------------------------------------------------------

    def test_duplicate_message_id_in_one_file_counts_once(self):
        """R4.3: breaks if streaming duplicates by message.id are summed again (the first occurrence is the one counted)."""
        t = self.write_lines(self.tpath(), [
            self.msg("dup", "m", 1, 1, 1, 1),
            self.msg("dup", "m", 50, 50, 50, 50),
            self.msg("dup", "m", 700, 700, 700, 700),
            self.msg("other", "m", 2, 2, 2, 2)])
        row = self.one(t)
        self.assertEqual(row["models"], {"m": {"input": 3, "output": 3, "cache_read": 3,
                                                 "cache_write": 3, "turns": 2}})

    def test_lines_without_id_are_always_counted(self):
        """R4.3: breaks if identical lines without message.id are deduplicated."""
        t = self.write_lines(self.tpath(), [self.msg(None, "m", 5, 1)] * 4)
        row = self.one(t)
        self.assertEqual(row["models"], {"m": self.totals(input=20, output=4, turns=4)})

    def test_dedupe_is_per_file(self):
        """R4.3: breaks if the id memory is shared across the main and subagent files ("in the same file" only)."""
        t = self.write_lines(self.tpath(), [self.msg("same", "m", 1)])
        self.write_lines(self.sub_dir() / "agent-1.jsonl", [self.msg("same", "m", 10)])
        self.write_lines(self.sub_dir() / "agent-2.jsonl", [self.msg("same", "m", 100), self.msg("same", "m", 100)])
        row = self.one(t)
        self.assertEqual(row["models"], {"m": self.totals(input=111, turns=3)})

    # ---- R4.4 ----------------------------------------------------------

    def test_status_no_transcript_when_path_missing(self):
        """R4.4: breaks if a missing transcript raises, writes no line, or gets another status."""
        row = self.one(self.folder / "does-not-exist.jsonl")
        self.assertEqual(row["status"], "no-transcript")
        self.assertEqual(row["models"], {})
        self.assertEqual(row["session_id"], self.SID)

    def test_status_no_transcript_when_unreadable(self):
        """R4.4: breaks if an unreadable transcript is reported as no-usage or ok, or crashes."""
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root can read mode 000 files")
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 1)])
        os.chmod(t, 0)
        self.addCleanup(os.chmod, t, 0o600)
        row = self.one(t)
        self.assertEqual(row["status"], "no-transcript")

    def test_status_no_usage_when_nothing_counted(self):
        """R4.4: breaks if a readable file with no countable line gets "ok" or "no-transcript", or is not logged."""
        for k, lines in enumerate([
                [], ["{broken", "[1]", '{"message": {"id": "x", "content": "hi"}}',
                     '{"type": "user", "message": {"role": "user", "content": "hello"}}']]):
            self.setUp()
            t = self.write_lines(self.tpath(), lines) if lines else self.tpath()
            if not lines:
                t.write_text("", encoding="utf-8")
            row = self.one(t)
            self.assertEqual(row["status"], "no-usage", k)
            self.assertEqual(row["models"], {}, k)

    def test_status_ok_when_something_counted(self):
        """R4.4: breaks if "ok" is used for a transcript with no counted line, or withheld when one line counted."""
        t = self.write_lines(self.tpath(), ["{broken", self.msg(None, "m", 0)])
        row = self.one(t)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["models"], {"m": self.totals(turns=1)})

    # ---- R4.5 ----------------------------------------------------------

    def test_runs_when_transcript_archiving_is_disabled(self):
        """R4.5: breaks if the ledger is tied to transcripts.enabled (nothing written when archiving is off)."""
        self.set_cfg("transcripts", {"enabled": False, "retention_days": 60, "sweep_seconds": 8})
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 8)])
        row = self.one(t)
        self.assertEqual(row["models"], {"m": self.totals(input=8, turns=1)})

    def test_on_by_default_when_usage_key_absent(self):
        """R4.5: breaks if the default of usage.enabled is false (missing key or empty object disables the ledger)."""
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 8)])
        for cfg in (None, {}):
            self.setUp()
            self.set_cfg("usage", cfg)
            t = self.write_lines(self.tpath(), [self.msg("a", "m", 8)])
            self.assertEqual(self.one(t)["status"], "ok")

    def test_switched_off_by_usage_enabled_false(self):
        """R4.5: breaks if usage.enabled=false is ignored, or the hook fails/prints when off."""
        self.set_cfg("usage", {"enabled": False})
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 8)])
        rc, out, err = self.run_hook(t)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.ledger_files(), [])
        self.assertNotIn("usage", out)

    def test_internal_error_is_emitted_and_exit_zero(self):
        """R4.5: breaks if an internal error raises out of the hook (non-zero exit/traceback) or lacks the usual message."""
        self.runtime.mkdir(parents=True, exist_ok=True)
        (self.runtime / "usage").write_text("a file where the folder should be", encoding="utf-8")
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 8)])
        rc, out, err = self.run_hook(t)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertRegex(out, r"⚠️ brain usage: errore interno \(\w+\)\.")

    def test_nothing_happens_in_a_cloud_session(self):
        """R4 + preamble: breaks if the ledger is written, or output is printed, when CLAUDE_CODE_REMOTE=true."""
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 8)])
        rc, out, err = self.run_hook(t, extra_env={"CLAUDE_CODE_REMOTE": "true"})
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.ledger_files(), [])
        self.assertEqual(out.strip(), "")

    # ---- R4.6 ----------------------------------------------------------

    def test_no_message_text_is_written(self):
        """R4.6: breaks if any message text, tool input, or extra field from the transcript lands in the ledger."""
        marker = "PRIVATE-MARKER-4242"
        line = json.dumps({"type": "assistant", "cwd": "/x/" + marker, "message": {
            "id": "a", "model": "m", "role": "assistant",
            "content": [{"type": "text", "text": marker}],
            "usage": {"input_tokens": 1, "output_tokens": 2, "service_tier": marker}}})
        user = json.dumps({"type": "user", "message": {"role": "user", "content": marker}})
        t = self.write_lines(self.tpath(), [user, line])
        self.write_lines(self.sub_dir() / "agent-1.jsonl", [line.replace('"a"', '"b"')])
        row = self.one(t)
        text = "".join(f.read_text(encoding="utf-8") for f in self.ledger_files())
        self.assertNotIn(marker, text)
        self.assertEqual(set(row), self.TOP)
        for tot in row["models"].values():
            self.assertEqual(set(tot), self.FIELDS)

    def test_model_name_is_cut_to_80_characters(self):
        """R4.6: breaks if the model name is written whole (or cut at another length)."""
        long_model = "claude-" + "x" * 120
        t = self.write_lines(self.tpath(), [self.msg("a", long_model, 3)])
        row = self.one(t)
        self.assertEqual(list(row["models"]), [long_model[:80]])
        self.assertEqual(len(next(iter(row["models"]))), 80)

    def test_short_model_name_is_kept_whole(self):
        """R4.6 boundary: breaks if names of up to 80 characters are cut shorter."""
        name = "m" * 80
        t = self.write_lines(self.tpath(), [self.msg("a", name, 3)])
        self.assertEqual(list(self.one(t)["models"]), [name])


if __name__ == "__main__":
    unittest.main()
