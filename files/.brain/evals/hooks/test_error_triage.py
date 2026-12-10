"""Acceptance tests for rules R5 and R7 of projects/brain-system/evals-observability/requirement.md
(night error pass: error_triage.py and its wiring into night_consolidate.run).

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_error_triage.py -v

Synthetic data only. error_triage.py is driven through its CLI; the night job through its CLI with a fake
`claude`. For R7 a stub error_triage module (the interface `run(root, cfg, date)`) is dropped into the
fixture to observe how the night job calls it.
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
import time
import unittest
from datetime import date as _date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC, Brain  # noqa: E402


class AcceptanceErrorTriageTests(unittest.TestCase):
    SCRIPT = ".claude/skills/brain-memory/scripts/error_triage.py"
    NIGHT = ".claude/skills/brain-memory/scripts/night_consolidate.py"
    PUSH = ".claude/skills/daily-journal/scripts/brain_push.py"
    TODAY = "2026-12-08"  # a Tuesday: not the night job's weekly day (Sunday)
    NOW = "2026-12-08T03:30:00+01:00"
    D1, D2, D3 = "2026-12-03", "2026-12-06", "2026-12-07"
    FAKE = r'''#!{py}
import json, os, sys
args = sys.argv[1:]
sys.stdin.read()
if "--json-schema" not in args:
    print(json.dumps({{"type": "result", "is_error": False, "result": "ok", "total_cost_usd": 0.001}}))
    sys.exit(0)
ops = json.loads(open(os.environ["FAKE_OPS"], encoding="utf-8").read())
print(json.dumps({{"type": "result", "is_error": False, "result": "", "structured_output": ops,
                  "total_cost_usd": 0.12}}))
'''
    FAKE_PUSH = r'''#!{py}
import json, os, sys
with open(os.environ["FAKE_PUSH_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
print(json.dumps({{"ok": True, "commit": "abc1234"}}))
'''
    STUB = '''import json, os
def run(root, cfg, date):
    with open(os.environ["ET_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"date": str(date), "cfg_is_dict": isinstance(cfg, dict)}) + "\\n")
    if os.environ.get("ET_RAISE"):
        raise RuntimeError("boom-xyz")
    return {"result": "shadow", "candidates": 7, "skipped": 0, "report": "x"}
'''
    TAIL = "; a session decides: backlog item, learning entry, or drop with a reason"

    # ---------------------------------------------------------------- fixture and helpers
    def setUp(self):
        self.b = Brain()
        self.root = self.b.root
        shutil.copytree(SRC / ".claude/skills/brain-memory/scripts", self.root / ".claude/skills/brain-memory/scripts",
                        dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        self.work = Path(tempfile.mkdtemp(prefix="et-work "))
        self.fake = self.work / "claude"
        self.fake.write_text(self.FAKE.format(py=PY), encoding="utf-8")
        self.fake.chmod(0o755)
        self.ops = self.work / "ops.json"
        self.ops.write_text(json.dumps({"operations": [], "signal": "none"}), encoding="utf-8")
        self.set_cfg("night", {"mode": "shadow"})

    def tearDown(self):
        self.b.cleanup()
        shutil.rmtree(self.work, ignore_errors=True)

    def rt(self, *parts):
        return self.root.joinpath(".brain", "runtime.nosync", *parts)

    def set_cfg(self, key, value):
        c = self.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        m = re.search(r"(```json brain-config\n)(.*?)(\n```)", t, re.S)
        cfg = json.loads(m.group(2))
        if value is None:
            cfg.pop(key, None)
        else:
            cfg[key] = value
        c.write_text(t[:m.start(2)] + json.dumps(cfg, indent=2) + t[m.end(2):], encoding="utf-8")

    def et(self, **kw):
        self.set_cfg("error_triage", kw)

    def sid(self, tag, i=0):
        return (tag + str(i)).ljust(8, "q") + "-end"

    def day_offset(self, base, n):
        return (_date.fromisoformat(base) + timedelta(days=n)).isoformat()

    def append(self, path, lines):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            for ln in lines:
                f.write((ln if isinstance(ln, str) else json.dumps(ln, ensure_ascii=False)) + "\n")

    def put_errors(self, error, rows, tool="Bash", where="pending", hour=10):
        """rows: [(session id, day)]; one failed capture entry each."""
        for sid, day in rows:
            e = {"at": f"{day}T{hour:02d}:00:00+01:00", "kind": "tool", "tool": tool, "failed": True, "error": error}
            self.append(self.rt("observations", where, f"{sid}.jsonl"), [e])

    def two(self, error, days=None, tag="ab", **kw):
        days = days or (self.D1, self.D2)
        self.put_errors(error, [(self.sid(tag, i), d) for i, d in enumerate(days)], **kw)

    def put_audit(self, day, tool="Bash", session="au0qqqqq-end", **fields):
        row = {"at": f"{day}T11:00:00+01:00", "session_id": session, "tool": tool, "outcome": "failure", "v": 3}
        row.update(fields)
        self.append(self.rt("audit", f"{day}.jsonl"), [row])

    def put_hook_error(self, day, hook="foo", message=None):
        self.append(self.rt("hook-errors", f"{day}.jsonl"),
                    [{"at": f"{day}T09:00:00+01:00", "hook": hook, "message": message or f"⚠️ brain {hook}: something broke"}])

    def put_usage(self, day, status="no-usage"):
        self.append(self.rt("usage", f"{day[:7]}.jsonl"),
                    [{"at": f"{day}T18:00:00+01:00", "session_id": "u" + day, "models": {}, "subagents": 0,
                      "status": status}])

    def put_test_run(self, day, ok, pattern=None):
        self.append(self.rt("test-ledger", "runs.jsonl"),
                    [{"at": f"{day}T12:00:00+01:00", "full": pattern is None, "pattern": pattern, "exit": 0 if ok else 1,
                      "ran": 5, "skipped": 0, "ok": ok, "seconds": 1.0, "jobs": 1, "hash": "x"}])

    def clear_signals(self):
        for sub in ("observations", "audit", "hook-errors", "usage", "test-ledger", "night"):
            shutil.rmtree(self.rt(sub), ignore_errors=True)

    def tri(self, date=None, now=None, args=()):
        env = dict(os.environ)
        env.pop("CLAUDE_PROJECT_DIR", None)
        env.pop("BRAIN_UNATTENDED", None)
        if now:
            env["BRAIN_TEST_NOW"] = now
        argv = [PY, str(self.root / self.SCRIPT), "run", "--root", str(self.root)]
        if date is not False:
            argv += ["--date", date or self.TODAY]
        p = subprocess.run(argv + list(args), capture_output=True, text=True, env=env, timeout=90)
        try:
            out = json.loads(p.stdout)
        except ValueError:
            out = None
        return p.returncode, out, p.stderr

    def cands(self, date=None, **kw):
        rc, out, err = self.tri(date, **kw)
        self.assertEqual(rc, 0, err)
        self.assertIsNotNone(out, err)
        return out["candidates"]

    def report(self, date=None):
        f = self.rt("night", f"errors-{date or self.TODAY}.md")
        return f.read_text(encoding="utf-8") if f.is_file() else ""

    def review_path(self):
        return self.root / "memory" / "night-review.md"

    def review(self):
        f = self.review_path()
        return f.read_text(encoding="utf-8") if f.is_file() else ""

    def git(self, *a):
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                       check=True, capture_output=True, text=True)

    def init_git(self):
        (self.root / ".gitignore").write_text(".brain/runtime.nosync/\n__pycache__/\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def brain_tree(self):
        out = {}
        for p in self.root.rglob("*"):
            rel = p.relative_to(self.root).as_posix()
            if p.is_file() and not rel.startswith((".brain/runtime.nosync/", ".git/")) and "__pycache__" not in rel:
                out[rel] = p.read_bytes()
        return out

    def live(self, **kw):
        self.et(mode="live", **kw)
        rc, out, err = self.tri()
        self.assertEqual(rc, 0, err)
        return out

    def two_sigs_order(self, text, a, b):
        return text.index(a) < text.index(b)

    # ---------------------------------------------------------------- R5.1 window
    def test_r51_window_includes_both_ends(self):
        """Breaks if the window is exclusive of its first day (date minus 6) or of `date`."""
        self.two("boom happened", days=("2026-12-02", "2026-12-08"))
        self.assertEqual(self.cands(), 1)

    def test_r51_window_excludes_the_day_before_it(self):
        """Breaks if the default window is longer than 7 days."""
        self.two("boom happened", days=("2026-12-01", "2026-12-08"))
        self.assertEqual(self.cands(), 0)

    def test_r51_window_excludes_days_after_date(self):
        """Breaks if signals dated after `date` are counted."""
        self.two("boom happened", days=("2026-12-08", "2026-12-09"))
        self.assertEqual(self.cands(), 0)

    def test_r51_window_days_config(self):
        """Breaks if error_triage.window_days is ignored (window fixed at 7)."""
        self.et(window_days=2)
        self.two("boom happened", days=("2026-12-07", "2026-12-08"))
        self.assertEqual(self.cands(), 1)
        self.clear_signals()
        self.two("boom happened", days=("2026-12-06", "2026-12-08"))
        self.assertEqual(self.cands(), 0)

    def test_r5_date_defaults_to_today_in_brain_time_zone(self):
        """Breaks if the default date is the UTC/system date instead of the brain time zone's local day
        (here 2026-12-07T23:30-05:00 is 2026-12-08 in Europe/Rome)."""
        self.two("boom happened", days=("2026-12-02", "2026-12-08"))
        rc, out, err = self.tri(date=False, now="2026-12-07T23:30:00-05:00")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["candidates"], 1)

    # ---------------------------------------------------------------- R5.2 signals
    def test_r52a_capture_errors_in_pending_claimed_and_done(self):
        """Breaks if one of pending/, claimed/*/ or done/ is not read."""
        for where in ("pending", "claimed/c1", "done"):
            with self.subTest(where=where):
                self.clear_signals()
                self.put_errors("boom happened", [("ex0qqqqq-end", self.D1)], where=where)
                self.put_errors("boom happened", [("pa0qqqqq-end", self.D2)], where="pending")
                self.assertEqual(self.cands(), 1)

    def test_r52a_only_failed_entries_with_an_error_are_signals(self):
        """Breaks if a successful Bash call with stderr, a failed entry with an empty error, or a non-tool
        entry counts as a signal."""
        for i, day in enumerate((self.D1, self.D2)):
            rows = [
                {"at": f"{day}T10:00:00+01:00", "kind": "tool", "tool": "Bash", "command": "ls", "error": "boom happened"},
                {"at": f"{day}T10:01:00+01:00", "kind": "tool", "tool": "Bash", "failed": True, "error": ""},
                {"at": f"{day}T10:02:00+01:00", "kind": "tool", "tool": "Bash", "failed": False, "error": "boom happened"},
                {"at": f"{day}T10:03:00+01:00", "kind": "prompt", "failed": True, "error": "boom happened"},
            ]
            self.append(self.rt("observations", "pending", f"{self.sid('ns', i)}.jsonl"), rows)
        self.assertEqual(self.cands(), 0)

    def test_r52b_audit_failures_are_signals_and_successes_are_not(self):
        """Breaks if audit lines are not read, or if outcome success lines count."""
        for day in (self.D1, self.D2):
            self.put_audit(day, session=self.sid("a", int(day[-1])), exit_code=2)
        self.assertEqual(self.cands(), 1)
        self.assertIn("Bash: exit 2", self.report())
        self.clear_signals()
        for day in (self.D1, self.D2):
            self.put_audit(day, session=self.sid("a", int(day[-1])), exit_code=2, outcome="success")
        self.assertEqual(self.cands(), 0)

    def test_r52c_hook_errors_have_no_session_and_qualify_on_two_days(self):
        """Breaks if hook-errors files are not read, or are dropped for lacking a session."""
        self.put_hook_error(self.D1)
        self.put_hook_error(self.D2)
        self.assertEqual(self.cands(), 1)

    def hook_error_at(self, day, hhmmss, hook="foo"):
        self.append(self.rt("hook-errors", f"{day}.jsonl"),
                    [{"at": f"{day}T{hhmmss}+01:00", "hook": hook, "message": f"⚠️ brain {hook}: something broke"}])

    def test_r52c_hook_errors_inside_a_recorded_test_run_are_skipped(self):
        """Breaks if hook-error lines inside [at, at + seconds] of any ledger line (at is the run start; here an
        ok:true run, edges included) are still counted."""
        self.hook_error_at(self.D1, "10:00:00")  # always counted, outside any run
        self.append(self.rt("test-ledger", "runs.jsonl"),
                    [{"at": f"{self.D2}T12:00:00+01:00", "full": True, "pattern": None, "exit": 0, "ran": 5,
                      "skipped": 0, "ok": True, "seconds": 600.0, "jobs": 1, "hash": "x"}])
        for t in ("12:00:00", "12:05:00", "12:10:00"):
            self.hook_error_at(self.D2, t)
        self.assertEqual(self.cands(), 0)

    def test_r52c_hook_errors_just_outside_a_test_run_are_counted(self):
        """Breaks if the skipped interval is wider than [at, at + seconds] (one second before the start or after
        the end must still count)."""
        for t in ("11:59:59", "12:10:01"):
            with self.subTest(time=t):
                self.clear_signals()
                self.hook_error_at(self.D1, "10:00:00")
                self.append(self.rt("test-ledger", "runs.jsonl"),
                            [{"at": f"{self.D2}T12:00:00+01:00", "full": True, "pattern": None, "exit": 0, "ran": 5,
                              "skipped": 0, "ok": True, "seconds": 600.0, "jobs": 1, "hash": "x"}])
                self.hook_error_at(self.D2, t)
                self.assertEqual(self.cands(), 1)

    def test_r52d_usage_no_usage_signature(self):
        """Breaks if usage lines are not a signal, only `no-usage` status is not selected, or the
        signature text differs from `usage: transcript has no usage lines`."""
        self.put_usage(self.D1)
        self.put_usage(self.D2)
        self.put_usage(self.D3, status="ok")
        self.assertEqual(self.cands(), 1)
        self.assertIn("usage: transcript has no usage lines", self.report())

    def test_r52d_usage_ok_lines_are_not_signals(self):
        """Breaks if usage lines with status ok are counted."""
        self.put_usage(self.D1, status="ok")
        self.put_usage(self.D2, status="ok")
        self.assertEqual(self.cands(), 0)

    def test_r52e_failing_test_runs_signature_full_and_pattern(self):
        """Breaks if ok:false runs are not signals, ok:true runs are, or the signature is not
        `tests: failing run (<pattern or "full">)`."""
        self.put_test_run(self.D1, False)
        self.put_test_run(self.D2, False)
        self.put_test_run(self.D1, False, pattern="test_x.py")
        self.put_test_run(self.D2, False, pattern="test_x.py")
        self.put_test_run(self.D1, True, pattern="test_good.py")
        self.put_test_run(self.D2, True, pattern="test_good.py")
        self.assertEqual(self.cands(), 2)
        rep = self.report()
        self.assertIn('tests: failing run (full)', rep)
        self.assertIn("tests: failing run (test_x.py)", rep)
        self.assertNotIn("test_good.py", rep)

    def test_r52_unreadable_lines_and_files_are_skipped_not_fatal(self):
        """Breaks if a malformed JSON line, a non-JSON-object line or an undecodable file in any signal source
        stops the run or hides the valid signals next to it."""
        self.two("boom happened")
        bad = ["not json {", "[1, 2]", "\"text\""]
        self.append(self.rt("observations", "pending", "zz0qqqqq-end.jsonl"), bad)
        self.append(self.rt("audit", f"{self.D1}.jsonl"), bad)
        self.append(self.rt("hook-errors", f"{self.D1}.jsonl"), bad)
        self.append(self.rt("usage", "2026-12.jsonl"), bad)
        self.append(self.rt("test-ledger", "runs.jsonl"), bad)
        (self.rt("observations", "done")).mkdir(parents=True, exist_ok=True)
        self.rt("observations", "done", "bin0qqqq-end.jsonl").write_bytes(b"\xff\xfe\x00\x81{\n")
        self.assertEqual(self.cands(), 1)

    def test_r52_a_double_never_inflates_a_count(self):
        """Breaks if counting is by lines instead of distinct sessions and days: one session repeating an error
        many times on one day, plus a second session the same day, must not qualify."""
        self.put_errors("boom happened", [(self.sid("dd", 0), self.D1)] * 5)
        self.put_errors("boom happened", [(self.sid("dd", 0), self.D1)] * 3, where="done")
        self.put_errors("boom happened", [(self.sid("dd", 1), self.D1)])
        self.assertEqual(self.cands(), 0)

    # ---------------------------------------------------------------- R5.3 signature
    def sig_report(self, a, b, tool="Bash"):
        self.put_errors(a, [(self.sid("sa"), self.D1)], tool=tool)
        self.put_errors(b, [(self.sid("sb"), self.D2)], tool=tool)
        n = self.cands()
        return n, self.report()

    def test_r53_paths_become_path(self):
        """Breaks if absolute paths are not replaced by `<path>` (two errors differing in a path stay apart)."""
        n, rep = self.sig_report("cannot open /home/ann/x.txt", "cannot open /tmp/zz/y/q.log")
        self.assertEqual(n, 1)
        self.assertIn("Bash: cannot open <path>", rep)
        self.assertNotIn("/home/ann", rep)

    def test_r53_long_digit_runs_become_n_and_short_ones_stay(self):
        """Breaks if runs of 4+ digits are not normalised to `<n>`, or if shorter numbers are normalised too."""
        n, rep = self.sig_report("timeout after 12345 ms", "timeout after 987654 ms")
        self.assertEqual(n, 1)
        self.assertIn("Bash: timeout after <n> ms", rep)
        self.clear_signals()
        n, _ = self.sig_report("retry 123 times", "retry 456 times")
        self.assertEqual(n, 0)

    def test_r53_hex_runs_become_n(self):
        """Breaks if hexadecimal runs of 4+ digits are not normalised to `<n>`."""
        n, rep = self.sig_report("bad commit 3f9a1c7e found", "bad commit 9b2d4e60 found")
        self.assertEqual(n, 1)
        self.assertIn("Bash: bad commit <n> found", rep)

    def test_r53_uuids_become_id(self):
        """Breaks if UUIDs are not replaced by `<id>` (or are mangled into `<n>` pieces)."""
        n, rep = self.sig_report("job 123e4567-e89b-12d3-a456-426614174000 failed",
                                 "job 9f8e7d6c-1234-4abc-8def-0123456789ab failed")
        self.assertEqual(n, 1)
        self.assertIn("Bash: job <id> failed", rep)

    def test_r53_quoted_strings_collapse(self):
        """Breaks if quoted strings are kept verbatim instead of `"…"`."""
        n, rep = self.sig_report('unknown option "--foo"', 'unknown option "--barbaz"')
        self.assertEqual(n, 1)
        self.assertIn('Bash: unknown option "…"', rep)

    def test_r53_whitespace_is_collapsed(self):
        """Breaks if runs of spaces/tabs are kept: `a   b\\t c` and `a b c` must give one signature."""
        n, rep = self.sig_report("alpha   beta\t gamma", "alpha beta gamma")
        self.assertEqual(n, 1)
        self.assertIn("Bash: alpha beta gamma", rep)

    def test_r53_head_is_first_non_empty_line_only(self):
        """Breaks if the head takes a later line or the whole text."""
        n, rep = self.sig_report("\n\n  real line here  \nsecond LINE-TWO", "real line here\nother LINE-THREE")
        self.assertEqual(n, 1)
        self.assertIn("Bash: real line here", rep)
        self.assertNotIn("LINE-TWO", rep)
        self.assertNotIn("LINE-THREE", rep)

    def test_r53_head_is_cut_to_120_characters(self):
        """Breaks if the head is not cut to 120 characters (here a 200 character first line)."""
        self.two("e" * 200)
        self.assertEqual(self.cands(), 1)
        rep = self.report()
        self.assertIn("Bash: " + "e" * 120, rep)
        self.assertNotIn("e" * 121, rep)

    def test_r53_exit_code_error_uses_exit_n_and_next_line(self):
        """Breaks if `Exit code N` first lines do not give `exit <N>: <next line normalised>` (negative N too)."""
        n, rep = self.sig_report("Exit code 2\nfile /a/b/c missing", "Exit code 2\nfile /x/y missing")
        self.assertEqual(n, 1)
        self.assertIn("Bash: exit 2: file <path> missing", rep)
        self.clear_signals()
        n, rep = self.sig_report("Exit code -9\nKilled", "Exit code -9\nKilled")
        self.assertEqual(n, 1)
        self.assertIn("Bash: exit -9: Killed", rep)

    def test_r53_different_exit_codes_are_different_signatures(self):
        """Breaks if the exit number is normalised away or ignored."""
        n, _ = self.sig_report("Exit code 2\nsame text", "Exit code 3\nsame text")
        self.assertEqual(n, 0)

    def test_r53_tool_is_part_of_the_signature(self):
        """Breaks if the tool name is not in the signature (errors of two tools merge)."""
        self.put_errors("same text", [(self.sid("t1"), self.D1)], tool="Bash")
        self.put_errors("same text", [(self.sid("t2"), self.D2)], tool="Read")
        self.assertEqual(self.cands(), 0)

    def test_r53_audit_failure_heads(self):
        """Breaks if audit heads are not `exit <N>`, `interrupted` or `failed` (in that precedence of presence)."""
        cases = [({"exit_code": 2}, "Bash: exit 2"), ({"interrupted": True}, "Bash: interrupted"), ({}, "Bash: failed")]
        for extra, expected in cases:
            with self.subTest(expected=expected):
                self.clear_signals()
                for i, day in enumerate((self.D1, self.D2)):
                    self.put_audit(day, session=self.sid("au", i), **extra)
                self.assertEqual(self.cands(), 1)
                self.assertIn(expected, self.report())

    def test_r53_hook_error_head_is_normalised_first_line(self):
        """Breaks if hook-error messages keep paths and long numbers, or the signature does not start with the
        hook name and `: `."""
        self.put_hook_error(self.D1, hook="night", message="⚠️ brain night: failed on /Users/q/file 12345")
        self.put_hook_error(self.D2, hook="night", message="⚠️ brain night: failed on /var/z/other 98765")
        self.assertEqual(self.cands(), 1)
        rep = self.report()
        self.assertIn("night: ", rep)
        self.assertIn("<path>", rep)
        self.assertIn("<n>", rep)
        self.assertNotIn("/Users/q", rep)
        self.assertNotIn("98765", rep)

    def test_r53_signatures_are_deterministic(self):
        """Breaks if a run depends on time, set order or randomness: two runs give identical signature sets."""
        self.two("alpha error")
        self.two("beta error", tag="cd")
        self.cands()
        first = sorted(re.findall(r"Bash: \w+ error", self.report()))
        shutil.rmtree(self.rt("night"))
        self.cands()
        self.assertEqual(sorted(re.findall(r"Bash: \w+ error", self.report())), first)
        self.assertEqual(len(first), 2)

    # ---------------------------------------------------------------- R5.4 candidate
    def test_r54_needs_two_distinct_sessions(self):
        """Breaks if one session on two days qualifies (min_sessions default 2)."""
        self.put_errors("boom happened", [(self.sid("one"), self.D1), (self.sid("one"), self.D2)])
        self.assertEqual(self.cands(), 0)

    def test_r54_needs_two_distinct_days(self):
        """Breaks if two sessions on one day qualify (min_days default 2)."""
        self.put_errors("boom happened", [(self.sid("tw", 0), self.D1), (self.sid("tw", 1), self.D1)])
        self.assertEqual(self.cands(), 0)

    def test_r54_exact_boundary_two_and_two_qualifies(self):
        """Breaks if the threshold is strictly greater than 2 sessions or days."""
        self.two("boom happened")
        self.assertEqual(self.cands(), 1)

    def test_r54_min_sessions_config(self):
        """Breaks if error_triage.min_sessions is ignored."""
        self.et(min_sessions=3)
        self.two("boom happened", days=(self.D1, self.D2))
        self.assertEqual(self.cands(), 0)
        self.put_errors("boom happened", [(self.sid("ab", 2), self.D3)])
        self.assertEqual(self.cands(), 1)

    def test_r54_min_days_config(self):
        """Breaks if error_triage.min_days is ignored."""
        self.et(min_days=3)
        self.put_errors("boom happened", [(self.sid("md", 0), self.D1), (self.sid("md", 1), self.D2),
                                          (self.sid("md", 2), self.D2)])
        self.assertEqual(self.cands(), 0)
        self.put_errors("boom happened", [(self.sid("md", 3), self.D3)])
        self.assertEqual(self.cands(), 1)

    def test_r54_sessionless_signal_counts_as_one_session_per_day(self):
        """Breaks if a no-session signal (hook error) counts as one session in total (so min_sessions 3 over
        3 days must qualify, over 2 days must not), or the same day twice counts as two."""
        self.et(min_sessions=3)
        self.put_hook_error(self.D1)
        self.put_hook_error(self.D1)
        self.put_hook_error(self.D2)
        self.assertEqual(self.cands(), 0)
        self.put_hook_error(self.D3)
        self.assertEqual(self.cands(), 1)

    def test_r54_same_day_hook_error_twice_is_not_a_candidate(self):
        """Breaks if two hook errors on one day qualify."""
        self.put_hook_error(self.D1)
        self.put_hook_error(self.D1)
        self.assertEqual(self.cands(), 0)

    # ---------------------------------------------------------------- R5.5 muting
    SIG = "Bash: boom happened"

    def seeded(self):
        self.two("boom happened")

    def test_r55_backlog_substring_skips_the_candidate_and_reports_it(self):
        """Breaks if memory/backlog.md is not consulted, matching is not by exact substring, or the skipped
        signature is not listed in the report and counted in `skipped`."""
        self.seeded()
        (self.root / "memory" / "backlog.md").write_text(f"# Backlog\n\n- fix later: {self.SIG} in nightly\n", encoding="utf-8")
        rc, out, err = self.tri()
        self.assertEqual((out["candidates"], out["skipped"]), (0, 1), err)
        self.assertIn(self.SIG, self.report())

    def test_r55_learning_file_skips(self):
        """Breaks if .brain/learning.md is not consulted."""
        self.seeded()
        (self.root / ".brain" / "learning.md").write_text(f"# Learning\n\n- seen: {self.SIG}\n", encoding="utf-8")
        rc, out, err = self.tri()
        self.assertEqual((out["candidates"], out["skipped"]), (0, 1), err)

    def test_r55_unrelated_text_does_not_skip(self):
        """Breaks if skipping is fuzzy (a partial or case-changed text mutes the candidate)."""
        self.seeded()
        (self.root / "memory" / "backlog.md").write_text("- Bash: boom\n- bash: BOOM HAPPENED\n", encoding="utf-8")
        rc, out, err = self.tri()
        self.assertEqual((out["candidates"], out["skipped"]), (1, 0), err)

    def test_r55_unticked_review_line_mutes_whatever_its_age(self):
        """Breaks if an unticked `- [ ]` night-review line under an old heading does not mute."""
        self.seeded()
        self.review_path().write_text(f"# Night review\n\n## 2025-01-01\n\n- [ ] error: {self.SIG} — x\n", encoding="utf-8")
        rc, out, err = self.tri()
        self.assertEqual((out["candidates"], out["skipped"]), (0, 1), err)

    def test_r55_ticked_line_mutes_for_less_than_30_days(self):
        """Breaks if the mute lasts other than 30 days: a ticked line under a heading N days before date
        mutes exactly when N < 30."""
        self.seeded()
        rnd = random.Random(55)
        offsets = [0, 1, 28, 29, 30, 31, 45] + [rnd.randint(2, 60) for _ in range(5)]
        for n in offsets:
            with self.subTest(days_before=n):
                heading = self.day_offset(self.TODAY, -n)
                self.review_path().write_text(f"# Night review\n\n## {heading}\n\n- [x] error: {self.SIG} — x\n",
                                              encoding="utf-8")
                rc, out, err = self.tri()
                self.assertEqual(out["skipped"], 1 if n < 30 else 0, err)

    # ---------------------------------------------------------------- R5.6 shadow
    def test_r56_shadow_by_default_writes_report_and_changes_nothing_else(self):
        """Breaks if default mode is not shadow, the result shape differs, the report is missing or not
        mode 0600, or anything outside the runtime folder changes."""
        self.seeded()
        before = self.brain_tree()
        rc, out, err = self.tri()
        self.assertEqual(rc, 0, err)
        self.assertEqual((out["result"], out["candidates"], out["skipped"]), ("shadow", 1, 0))
        rep = self.rt("night", f"errors-{self.TODAY}.md")
        self.assertTrue(rep.is_file())
        self.assertEqual(rep.stat().st_mode & 0o777, 0o600)
        path = Path(out["report"])
        self.assertTrue((path if path.is_absolute() else self.root / path).samefile(rep))
        self.assertEqual(self.brain_tree(), before)

    def test_r56_explicit_shadow_never_touches_night_review(self):
        """Breaks if shadow mode writes memory/night-review.md."""
        self.seeded()
        self.et(mode="shadow")
        self.tri()
        self.assertFalse(self.review_path().exists())

    def test_r56_report_lists_dates_and_at_most_two_evidence_pointers(self):
        """Breaks if the report omits first/last day or lists more than two `session <8 chars> at <time>`
        pointers per candidate, or uses more than the first 8 characters of the session id."""
        ids = [self.sid("ev", i) for i in range(4)]
        days = [self.D1, self.D2, self.D1, self.D2]
        self.put_errors("boom happened", list(zip(ids, days)))
        self.assertEqual(self.cands(), 1)
        rep = self.report()
        self.assertIn(self.D1, rep)
        self.assertIn(self.D2, rep)
        found = re.findall(r"session (\S{8}) at \S", rep)
        self.assertTrue(1 <= len(found) <= 2, rep)
        self.assertTrue(set(found) <= {i[:8] for i in ids}, rep)
        for i in ids:
            self.assertNotIn(i, rep)

    def test_r5_mode_off_writes_nothing(self):
        """Breaks if mode off still writes a report or the review file."""
        self.seeded()
        self.et(mode="off")
        rc, out, err = self.tri()
        self.assertEqual(rc, 0, err)
        self.assertFalse(self.rt("night", f"errors-{self.TODAY}.md").exists())
        self.assertFalse(self.review_path().exists())

    def test_r5_unknown_mode_fails_and_writes_nothing(self):
        """Breaks if an unknown mode is accepted, or still writes the report or review."""
        self.seeded()
        self.et(mode="bogus")
        rc, out, err = self.tri()
        self.assertEqual(out["result"], "failed", err)
        self.assertIn("reason", out)
        self.assertFalse(self.rt("night", f"errors-{self.TODAY}.md").exists())
        self.assertFalse(self.review_path().exists())

    # ---------------------------------------------------------------- R5.7 live
    def test_r57_live_creates_review_with_heading_section_and_exact_line(self):
        """Breaks if live does not create memory/night-review.md with the night job's heading, a `## <date>`
        section, and the exact line `- [ ] error: <sig> — <s> sessions, <d> days, <first>..<last>; evidence:
        <pointers>; a session decides: ...`; or if the result does not name the written path."""
        self.seeded()
        self.init_git()
        out = self.live()
        self.assertEqual(out["result"], "live")
        self.assertIn("memory/night-review.md", json.dumps(out))
        text = self.review()
        self.assertTrue(text.startswith("# Night review"), text)
        self.assertIn(f"\n## {self.TODAY}\n", text)
        lines = [l for l in text.splitlines() if l.startswith("- [ ] error:")]
        self.assertEqual(len(lines), 1)
        head = f"- [ ] error: {self.SIG} — 2 sessions, 2 days, {self.D1}..{self.D2}; evidence: session "
        self.assertTrue(lines[0].startswith(head), lines[0])
        self.assertTrue(lines[0].endswith(self.TAIL), lines[0])
        self.assertTrue(self.rt("night", f"errors-{self.TODAY}.md").is_file())

    def test_r57_live_appends_to_existing_file_and_keeps_it(self):
        """Breaks if an existing review file is overwritten instead of appended to."""
        self.seeded()
        self.review_path().write_text("# Night review\n\nintro\n\n## 2026-11-01\n\n- [ ] keep-me-line\n", encoding="utf-8")
        self.init_git()
        self.live()
        text = self.review()
        self.assertTrue(text.startswith("# Night review\n\nintro\n\n## 2026-11-01\n\n- [ ] keep-me-line\n"), text)
        self.assertIn(f"- [ ] error: {self.SIG}", text)

    def test_r57_rerun_does_not_repeat_the_line(self):
        """Breaks if running twice appends the same candidate line again."""
        self.seeded()
        self.init_git()
        self.live()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "review")
        self.live()
        self.assertEqual(self.review().count(f"error: {self.SIG} —"), 1)

    def test_r57_dirty_review_file_is_left_alone_and_result_says_so(self):
        """Breaks if live writes into a night-review.md that has uncommitted changes, or the result does not
        say so (it must mention `uncommitted`)."""
        self.seeded()
        self.review_path().write_text("# Night review\n", encoding="utf-8")
        self.init_git()
        mine = "# Night review\n\n- [ ] someone else's work\n"
        self.review_path().write_text(mine, encoding="utf-8")
        out = self.live()
        self.assertEqual(self.review(), mine)
        self.assertIn("uncommitted", json.dumps(out).lower())

    def test_r57_live_never_writes_backlog_or_learning(self):
        """Breaks if live appends to memory/backlog.md or .brain/learning.md."""
        self.seeded()
        b = self.root / "memory" / "backlog.md"
        lr = self.root / ".brain" / "learning.md"
        b.write_text("# Backlog\n\n- unrelated\n", encoding="utf-8")
        lr.write_text("# Learning\n\n- unrelated\n", encoding="utf-8")
        self.init_git()
        self.live()
        self.assertEqual(b.read_text(encoding="utf-8"), "# Backlog\n\n- unrelated\n")
        self.assertEqual(lr.read_text(encoding="utf-8"), "# Learning\n\n- unrelated\n")

    # ---------------------------------------------------------------- R5.8 maximum and order
    def test_r58_max_candidates_keeps_the_ones_with_most_sessions(self):
        """Breaks if error_triage.max_candidates is ignored or the cut keeps the wrong candidates
        (ranking is most sessions first)."""
        names = [("alpha", 6), ("beta", 5), ("gamma", 4), ("delta", 3), ("epsilon", 2)]
        random.Random(8).shuffle(names)
        for name, k in names:
            self.put_errors(f"fail kind {name}", [(self.sid(name[:3], i), (self.D1, self.D2)[i % 2]) for i in range(k)])
        self.init_git()
        out = self.live(max_candidates=3)
        self.assertEqual(out["candidates"], 3)
        text = self.review()
        for name in ("alpha", "beta", "gamma"):
            self.assertIn(f"fail kind {name} —", text)
        for name in ("delta", "epsilon"):
            self.assertNotIn(f"fail kind {name}", text)
        self.assertTrue(text.index("kind alpha") < text.index("kind beta") < text.index("kind gamma"))

    def test_r58_default_maximum_is_ten(self):
        """Breaks if the default cap is not 10."""
        for i in range(12):
            self.two(f"kind {chr(97 + i) * 3}", tag=chr(97 + i) + "x")
        self.assertEqual(self.cands(), 10)

    def test_r58_ties_break_by_days_then_signature(self):
        """Breaks if equal-session candidates are not ordered by most days, then by signature text."""
        self.two("tie bbb", tag="bb")
        self.two("tie aaa", tag="aa")
        self.put_errors("tie ccc", [(self.sid("cc", 0), self.D1), (self.sid("cc", 1), self.D2), (self.sid("cc", 1), self.D3)])
        self.init_git()
        self.live()
        text = self.review()
        self.assertTrue(text.index("tie ccc") < text.index("tie aaa") < text.index("tie bbb"), text)

    # ---------------------------------------------------------------- R5.9 no turn text
    def test_r59_no_prompt_turn_command_or_later_line_text_leaks(self):
        """Breaks if any report, review line or result carries prompt text, a turn tail, a Bash command, or
        error text beyond the normalised head."""
        for i, day in enumerate((self.D1, self.D2)):
            sid = self.sid("lk", i)
            rows = [
                {"at": f"{day}T09:00:00+01:00", "kind": "prompt", "text": "PROMPT-MARK please do things"},
                {"at": f"{day}T09:01:00+01:00", "kind": "turn", "tail": "TURN-MARK done"},
                {"at": f"{day}T09:02:00+01:00", "kind": "tool", "tool": "Bash", "command": "echo CMD-MARK", "failed": True,
                 "error": "Exit code 2\nsecond line\nTHIRD-MARK"},
            ]
            self.append(self.rt("observations", "pending", f"{sid}.jsonl"), rows)
        self.init_git()
        out = self.live()
        blob = self.report() + self.review() + json.dumps(out)
        for mark in ("PROMPT-MARK", "TURN-MARK", "CMD-MARK", "THIRD-MARK"):
            self.assertNotIn(mark, blob)
        self.assertIn("Bash: exit 2: second line", self.report())

    # ---------------------------------------------------------------- R7 wiring
    def put_session(self, sid, prompts, end=True, age_s=3600):
        rows = [{"at": "2026-12-07T20:00:00+01:00", "kind": "prompt", "text": p} for p in prompts]
        if end:
            rows.append({"at": "2026-12-07T20:05:00+01:00", "kind": "end", "reason": "exit"})
        f = self.rt("observations", "pending", f"{sid}.jsonl")
        self.append(f, rows)
        t = time.time() - age_s
        os.utime(f, (t, t))

    def install_stub(self):
        (self.root / self.SCRIPT).write_text(self.STUB, encoding="utf-8")
        self.log = self.work / "et.jsonl"

    def stub_calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines() if l.strip()]

    def install_push(self):
        p = self.root / self.PUSH
        p.write_text(self.FAKE_PUSH.format(py=PY), encoding="utf-8")
        p.chmod(0o755)

    def pushes(self):
        f = self.work / "push.jsonl"
        return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def review_pushes(self):
        """Push calls whose --only list holds night-review.md (a new brain also triggers older generator commits)."""
        out = []
        for args in self.pushes():
            only = [args[i + 1] for i, a in enumerate(args) if a == "--only"]
            if "memory/night-review.md" in only:
                out.append(args)
        return out

    def night(self, *extra, raise_in_triage=False):
        env = dict(os.environ)
        env.update({"BRAIN_TEST_NOW": self.NOW, "FAKE_OPS": str(self.ops), "FAKE_PUSH_LOG": str(self.work / "push.jsonl"),
                    "ET_LOG": str(self.work / "et.jsonl")})
        if raise_in_triage:
            env["ET_RAISE"] = "1"
        env.pop("CLAUDE_PROJECT_DIR", None)
        env.pop("BRAIN_UNATTENDED", None)
        p = subprocess.run([PY, str(self.root / self.NIGHT), "run", "--root", str(self.root), "--claude", str(self.fake),
                            *extra], capture_output=True, text=True, env=env, timeout=120)
        out = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, out, p.stderr

    def test_r7_called_once_with_today_and_result_stored(self):
        """Breaks if the night job never calls error_triage.run, calls it more than once, passes a date other
        than the local today, or does not store its return value under `error_triage`."""
        self.install_stub()
        rc, out, err = self.night("--force")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.stub_calls(), [{"date": self.TODAY, "cfg_is_dict": True}])
        self.assertEqual(out["error_triage"], {"result": "shadow", "candidates": 7, "skipped": 0, "report": "x"})

    def test_r7_called_once_in_each_night_mode_with_a_session_to_read(self):
        """Breaks if the call is skipped in shadow or live mode, or repeated when the worker runs."""
        self.install_stub()
        self.put_session("s1", ["please ingest the anthropic memory page", "again"])
        for mode in ("shadow", "live"):
            with self.subTest(mode=mode):
                self.log.unlink(missing_ok=True)
                shutil.rmtree(self.rt("night"), ignore_errors=True)
                self.set_cfg("night", {"mode": mode})
                rc, out, err = self.night("--force")
                self.assertEqual(rc, 0, err)
                self.assertEqual(len(self.stub_calls()), 1)
                self.assertEqual(out["error_triage"]["candidates"], 7)

    def test_r7_not_called_when_night_mode_is_off(self):
        """Breaks if error_triage runs while night.mode is off."""
        self.install_stub()
        self.set_cfg("night", {"mode": "off"})
        rc, out, err = self.night("--force")
        self.assertEqual(out["result"], "off")
        self.assertEqual(self.stub_calls(), [])

    def test_r7_not_called_when_stopped(self):
        """Breaks if the call happens before the STOP check."""
        self.install_stub()
        (self.rt("night")).mkdir(parents=True, exist_ok=True)
        self.rt("night", "STOP").write_text("", encoding="utf-8")
        rc, out, err = self.night("--force")
        self.assertEqual(out["result"], "stopped")
        self.assertEqual(self.stub_calls(), [])

    def test_r7_not_called_again_the_same_day(self):
        """Breaks if the call happens before the once-a-day check (a second run without --force)."""
        self.install_stub()
        self.night()
        self.assertEqual(len(self.stub_calls()), 1)
        rc, out, err = self.night()
        self.assertEqual(out["result"], "done-today")
        self.assertEqual(len(self.stub_calls()), 1)

    def test_r7_called_before_the_busy_check(self):
        """Breaks if the call is placed after the busy check (an open recent session must not prevent it)."""
        self.install_stub()
        self.put_session("open1", ["working right now"], end=False, age_s=60)
        rc, out, err = self.night("--force")
        self.assertEqual(out["result"], "busy")
        self.assertEqual(len(self.stub_calls()), 1)

    def test_r7_exception_is_recorded_and_the_night_continues(self):
        """Breaks if an exception in error_triage aborts the night, or is not recorded as
        `error_triage_error` in the run result."""
        self.install_stub()
        self.put_session("s1", ["please ingest the anthropic memory page", "again"])
        rc, out, err = self.night("--force", raise_in_triage=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["result"], "shadow")
        self.assertIn("boom-xyz", json.dumps(out["error_triage_error"]))
        self.assertTrue((self.rt("night") / "shadow-2026-12-08.md").is_file())

    def test_r7_exception_on_a_nothing_night_still_finishes(self):
        """Breaks if the exception stops a night that had nothing to read from finishing normally."""
        self.install_stub()
        rc, out, err = self.night("--force", raise_in_triage=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["result"], "nothing")
        self.assertIn("error_triage_error", out)

    def test_r7_real_pass_result_and_report_through_the_night_job(self):
        """Breaks if the real error_triage is not wired in: result under `error_triage` and the
        night/errors-<date>.md report must exist after a shadow night."""
        self.two("boom happened")
        rc, out, err = self.night("--force")
        self.assertEqual(rc, 0, err)
        self.assertEqual((out["error_triage"]["result"], out["error_triage"]["candidates"]), ("shadow", 1))
        self.assertIn(self.SIG, self.report())
        self.assertFalse(self.review_path().exists())

    def test_r7_live_review_file_is_committed_alone_when_night_writes_nothing(self):
        """Breaks if memory/night-review.md, written by the error pass in a night that writes nothing else, is not
        committed (exactly one brain_push call with `--only memory/night-review.md`)."""
        self.two("boom happened", where="done")
        self.set_cfg("night", {"mode": "live"})
        self.init_git()
        self.install_push()
        rc, out, err = self.night("--force")
        self.assertEqual(rc, 0, err)
        self.assertIn(f"- [ ] error: {self.SIG}", self.review())
        (args,) = self.review_pushes()
        only = [args[i + 1] for i, a in enumerate(args) if a == "--only"]
        self.assertEqual(only, ["memory/night-review.md"])

    def test_r7_live_review_file_is_committed_with_the_nights_other_files(self):
        """Breaks if the review path is left out of the night's own commit when the night also writes files
        (one push call whose `--only` list holds night-review.md and the night's insight)."""
        self.two("boom happened", where="done")
        self.put_session("s1", ["please ingest the anthropic memory page", "again"])
        self.ops.write_text(json.dumps({"operations": [{
            "op": "add", "target": "memory", "lesson": "{{OWNER}} wants the shadow report read before going live.",
            "evidence": {"session": "s1", "quote": "please ingest the anthropic memory page"}}],
            "signal": "enough"}), encoding="utf-8")
        self.set_cfg("night", {"mode": "live"})
        self.init_git()
        self.install_push()
        rc, out, err = self.night("--force")
        self.assertEqual(rc, 0, err)
        (args,) = self.review_pushes()
        only = [args[i + 1] for i, a in enumerate(args) if a == "--only"]
        self.assertIn("memory/night-review.md", only)
        self.assertTrue(any(p.startswith("memory/insights/") for p in only), only)
        self.assertEqual(len(only), len(set(only)))


if __name__ == "__main__":
    unittest.main()
