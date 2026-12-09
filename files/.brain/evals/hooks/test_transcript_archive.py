"""Acceptance tests for the SessionEnd transcript archive hook (task transcript-archive).

Requirement: projects/brain-system/init-prompt-v0/proposals/item-22-transcripts-spec.md

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_transcript_archive.py -v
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC, BrainTestCase  # noqa: E402


class AcceptanceTranscriptArchiveTests(BrainTestCase):
    HOOK = "transcript-archive.py"
    SECRET = "sk-ant-" + "a" * 30
    DAY = 86400
    COMMAND = ('[ -f "$CLAUDE_PROJECT_DIR/.claude/hooks/transcript-archive.py" ] && '
               'python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/transcript-archive.py" || true')

    # ---- helpers -------------------------------------------------------

    def setUp(self):
        super().setUp()
        self.ext = Path(tempfile.mkdtemp(prefix="tr-ext-")).resolve()
        self.addCleanup(shutil.rmtree, self.ext, True)
        self.folder = self.ext / "project-folder"
        self.folder.mkdir()
        self.A = self.b.root / ".brain" / "runtime.nosync" / "transcripts"

    def set_cfg(self, value, absent=False):
        """Set (or remove) the top-level `transcripts` key of the brain config."""
        p = self.b.root / ".brain" / "config.md"
        t = p.read_text(encoding="utf-8")
        m = re.search(r"(```json brain-config\n)(.*?)(\n```)", t, re.S)
        conf = json.loads(m.group(2))
        conf.pop("transcripts", None)
        if not absent:
            conf["transcripts"] = value
        p.write_text(t[:m.start(2)] + json.dumps(conf, indent=2) + t[m.end(2):], encoding="utf-8")

    def run_hook(self, current, raw=None):
        """Run the hook without the harness' fixed clock; returns (rc, stdout, stderr)."""
        payload = {"session_id": "sess-T", "hook_event_name": "SessionEnd", "reason": "exit",
                   "cwd": str(self.b.root)}
        if current is not None:
            payload["transcript_path"] = current if not isinstance(current, Path) else str(current)
        env = self.b.env()
        env.pop("BRAIN_TEST_NOW", None)
        p = subprocess.run([PY, str(self.b.root / ".claude" / "hooks" / self.HOOK)],
                           input=raw if raw is not None else json.dumps(payload),
                           capture_output=True, text=True, env=env, timeout=60)
        return p.returncode, p.stdout, p.stderr

    def mk(self, path, text="line\n", age=3600, data=None):
        """Create a file with an odd nanosecond mtime `age` seconds in the past."""
        path.parent.mkdir(parents=True, exist_ok=True)
        if data is None:
            path.write_text(text, encoding="utf-8")
        else:
            path.write_bytes(data)
        self.set_age(path, age)
        return path

    def set_age(self, path, age):
        ns = time.time_ns() - int(age * 10 ** 9) - 123456789
        os.utime(path, ns=(ns, ns))

    def mode(self, path):
        return os.stat(path).st_mode & 0o777

    def archived(self):
        """Relative POSIX paths of every regular file under A."""
        if not self.A.is_dir():
            return []
        return sorted(str(p.relative_to(self.A)) for p in self.A.rglob("*") if p.is_file())

    def reset_archive(self):
        shutil.rmtree(self.A, ignore_errors=True)

    # ---- 1. configuration: on / off ------------------------------------

    def test_default_on_when_key_enabled_or_non_object(self):
        cases = [("absent", None, True), ("empty object", {}, False), ("enabled true", {"enabled": True}, False),
                 ("only retention", {"retention_days": 5}, False)]
        for name, val, absent in cases:
            with self.subTest(name):
                self.reset_archive()
                self.set_cfg(val, absent=absent)
                cur = self.mk(self.folder / "cur.jsonl", "hello\n")
                rc, out, _ = self.run_hook(cur)
                self.assertEqual(rc, 0)
                self.assertEqual(out.strip(), "")
                self.assertEqual(self.archived(), ["cur.jsonl"])
        for val in ("off", 5, [], None, True, False, 0, "false"):
            with self.subTest(non_object=val):
                self.reset_archive()
                self.set_cfg(val)
                rc, _, _ = self.run_hook(self.folder / "cur.jsonl")
                self.assertEqual(rc, 0)
                self.assertEqual(self.archived(), ["cur.jsonl"])

    def test_off_values_copy_nothing(self):
        cur = self.mk(self.folder / "cur.jsonl", "hello\n")
        self.mk(self.folder / "sib.jsonl", "sib\n")
        for val in (False, "yes", 1, None, 0, "true", [], {}):
            with self.subTest(enabled=val):
                self.reset_archive()
                self.set_cfg({"enabled": val})
                rc, out, _ = self.run_hook(cur)
                self.assertEqual(rc, 0)
                self.assertEqual(out.strip(), "")
                self.assertEqual(self.archived(), [])

    def test_off_still_prunes(self):
        self.set_cfg({"enabled": False})
        old = self.mk(self.A / "s" / "old.jsonl", age=100 * self.DAY)
        new = self.mk(self.A / "s" / "new.jsonl", age=1 * self.DAY)
        rc, out, _ = self.run_hook(self.mk(self.folder / "cur.jsonl"))
        self.assertEqual(rc, 0)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertFalse((self.A / "cur.jsonl").exists())

    # ---- 2. copy, redaction, modes, mtime ------------------------------

    def test_copy_redacts_secret_and_keeps_everything_else(self):
        data = (b"plain line one\n"
                + f"before {self.SECRET} after\r\n".encode()
                + b"bad \xff byte\n"
                + b"last line without end")
        cur = self.mk(self.folder / "cur.jsonl", data=data)
        rc, out, err = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), "")
        raw = (self.A / "cur.jsonl").read_bytes().decode("utf-8")
        self.assertNotIn(self.SECRET, raw)
        self.assertTrue(raw.startswith("plain line one\nbefore "))
        self.assertIn(" after\r\nbad � byte\nlast line without end", raw)
        self.assertEqual(raw.count("\n"), 3)
        self.assertEqual(raw.count("\r\n"), 1)
        self.assertFalse(raw.endswith("\n"))
        self.assertNotIn(self.SECRET, out + err)

    def test_copy_without_secrets_is_byte_identical(self):
        data = "alpha\nbeta ü 测试\r\ngamma\n".encode("utf-8")
        cur = self.mk(self.folder / "cur.jsonl", data=data)
        self.run_hook(cur)
        self.assertEqual((self.A / "cur.jsonl").read_bytes(), data)

    def test_modes_file_0600_folders_0700(self):
        cur = self.mk(self.folder / "cur.jsonl")
        os.chmod(cur, 0o644)
        self.mk(self.folder / "cur" / "subagents" / "a1.jsonl")
        self.run_hook(cur)
        self.assertEqual(self.mode(self.A / "cur.jsonl"), 0o600)
        self.assertEqual(self.mode(self.A / "cur" / "subagents" / "a1.jsonl"), 0o600)
        self.assertEqual(self.mode(self.A), 0o700)
        self.assertEqual(self.mode(self.A / "cur"), 0o700)
        self.assertEqual(self.mode(self.A / "cur" / "subagents"), 0o700)

    def test_existing_archive_folder_is_set_to_0700(self):
        self.A.mkdir(parents=True)
        os.chmod(self.A, 0o755)
        self.run_hook(self.mk(self.folder / "cur.jsonl"))
        self.assertEqual(self.mode(self.A), 0o700)

    def test_mtime_is_copied_in_nanoseconds(self):
        cur = self.mk(self.folder / "cur.jsonl")
        sib = self.mk(self.folder / "sib.jsonl", age=7200)
        sub = self.mk(self.folder / "cur" / "subagents" / "a1.jsonl", age=5000)
        self.run_hook(cur)
        for src, dst in ((cur, "cur.jsonl"), (sib, "sib.jsonl"), (sub, "cur/subagents/a1.jsonl")):
            with self.subTest(dst):
                self.assertEqual((self.A / dst).stat().st_mtime_ns, src.stat().st_mtime_ns)

    def test_up_to_date_destination_is_not_rewritten(self):
        cur = self.mk(self.folder / "cur.jsonl", "real content\n")
        dst = self.mk(self.A / "cur.jsonl", "STALE-MARKER\n")
        ns = cur.stat().st_mtime_ns
        os.utime(dst, ns=(ns, ns))
        self.mk(self.folder / "sib.jsonl", "sib\n", age=5000)
        self.run_hook(cur)
        self.assertEqual(dst.read_text(encoding="utf-8"), "STALE-MARKER\n")
        self.assertEqual((self.A / "sib.jsonl").read_text(encoding="utf-8"), "sib\n")  # positive control

    def test_destination_with_different_mtime_is_rewritten(self):
        cur = self.mk(self.folder / "cur.jsonl", "real content\n")
        ns = cur.stat().st_mtime_ns
        for delta in (-10 * 10 ** 9, 10 * 10 ** 9, 1):
            with self.subTest(delta_ns=delta):
                dst = self.mk(self.A / "cur.jsonl", "STALE-MARKER\n")
                os.utime(dst, ns=(ns + delta, ns + delta))
                self.run_hook(cur)
                self.assertEqual(dst.read_text(encoding="utf-8"), "real content\n")
                self.assertEqual(dst.stat().st_mtime_ns, ns)

    def test_changed_source_is_copied_again(self):
        cur = self.mk(self.folder / "cur.jsonl", "v1\n")
        self.run_hook(cur)
        cur.write_text("v2 longer\n", encoding="utf-8")
        self.set_age(cur, 1800)
        self.run_hook(cur)
        self.assertEqual((self.A / "cur.jsonl").read_text(encoding="utf-8"), "v2 longer\n")

    # ---- 3. subagents and siblings -------------------------------------

    def test_subagents_copied_not_recursive_and_filtered(self):
        cur = self.mk(self.folder / "cur.jsonl")
        sd = self.folder / "cur" / "subagents"
        self.mk(sd / "agent-1.jsonl", "one\n")
        self.mk(sd / "agent-2.jsonl", "two\n")
        self.mk(sd / "notes.txt", "no\n")
        self.mk(sd / "deeper" / "agent-3.jsonl", "no\n")
        self.mk(sd / ".hidden.jsonl", "no\n")
        self.mk(sd / "bad name.jsonl", "no\n")
        self.mk(self.folder / "cur" / "other.jsonl", "no\n")
        self.run_hook(cur)
        self.assertEqual(self.archived(), ["cur.jsonl", "cur/subagents/agent-1.jsonl", "cur/subagents/agent-2.jsonl"])
        self.assertEqual((self.A / "cur/subagents/agent-1.jsonl").read_text(encoding="utf-8"), "one\n")

    def test_siblings_and_their_subagents_are_copied(self):
        cur = self.mk(self.folder / "cur.jsonl")
        self.mk(self.folder / "old1.jsonl", "o1\n", age=9000)
        self.mk(self.folder / "old2.jsonl", "o2\n", age=8000)
        self.mk(self.folder / "old2" / "subagents" / "x.jsonl", "sx\n")
        self.mk(self.folder / "readme.txt", "no\n")
        self.mk(self.folder / "nested" / "deep.jsonl", "no\n")
        self.run_hook(cur)
        self.assertEqual(self.archived(), ["cur.jsonl", "old1.jsonl", "old2.jsonl", "old2/subagents/x.jsonl"])

    def test_sweep_stops_at_deadline_but_current_is_always_copied(self):
        cur = self.mk(self.folder / "cur.jsonl")
        for i in range(5):
            self.mk(self.folder / f"sib{i}.jsonl", age=5000 + i)
        self.set_cfg({"sweep_seconds": 1e-9})
        self.run_hook(cur)
        self.assertEqual(self.archived(), ["cur.jsonl"])

    def test_sweep_seconds_invalid_values_fall_back_to_8_and_valid_ones_work(self):
        cur = self.mk(self.folder / "cur.jsonl")
        self.mk(self.folder / "sib.jsonl", age=5000)
        for val in (0, -1, True, "5", None, [], 3, 2.5):
            with self.subTest(sweep=val):
                self.reset_archive()
                self.set_cfg({"sweep_seconds": val})
                self.run_hook(cur)
                self.assertEqual(self.archived(), ["cur.jsonl", "sib.jsonl"])

    # ---- 4. eligibility ------------------------------------------------

    def test_generated_names_follow_the_pattern(self):
        rng = random.Random(22)
        tail = "abcdefghijklmnopqrstuvwxyz0123456789._-"
        head = "abcdefghijklmnopqrstuvwxyz0123456789"
        good, bad, seen = [], [], {"cur.jsonl"}
        while len(good) < 15:
            n = rng.choice(head) + "".join(rng.choice(tail) for _ in range(rng.randint(0, 10))) + ".jsonl"
            if n not in seen:
                seen.add(n)
                good.append(n)
        while len(bad) < 15:
            kind = rng.choice(["lead", "space", "char", "ext"])
            core = "".join(rng.choice(head) for _ in range(rng.randint(1, 6)))
            n = {"lead": rng.choice(".-_") + core + ".jsonl", "space": core + " " + core + ".jsonl",
                 "char": core + rng.choice("$+é@") + ".jsonl", "ext": core + rng.choice([".json", ".jsonl.txt", ""])}[kind]
            if n not in seen:
                seen.add(n)
                bad.append(n)
        cur = self.mk(self.folder / "cur.jsonl")
        for n in good + bad:
            self.mk(self.folder / n, "x\n", age=5000)
        self.run_hook(cur)
        self.assertEqual(self.archived(), sorted(["cur.jsonl"] + good))

    def test_ineligible_current_copies_and_sweeps_nothing(self):
        for name in ("bad name.jsonl", ".hidden.jsonl", "_x.jsonl", "-x.jsonl", "x.json", "é.jsonl"):
            with self.subTest(name):
                self.reset_archive()
                cur = self.mk(self.folder / name)
                self.mk(self.folder / "good-sibling.jsonl", age=5000)
                rc, out, _ = self.run_hook(cur)
                self.assertEqual(rc, 0)
                self.assertEqual(out.strip(), "")
                self.assertEqual(self.archived(), [])

    def test_directory_named_like_a_transcript_is_ignored_quietly(self):
        cur = self.mk(self.folder / "cur.jsonl")
        (self.folder / "dir.jsonl").mkdir()
        rc, out, _ = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), "")
        self.assertEqual(self.archived(), ["cur.jsonl"])

    def test_symlinked_current_is_refused_and_nothing_swept(self):
        target = self.mk(self.ext / "elsewhere" / "target.jsonl", "secret-ish\n")
        link = self.folder / "link.jsonl"
        link.symlink_to(target)
        self.mk(self.folder / "good-sibling.jsonl", age=5000)
        rc, out, _ = self.run_hook(link)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), "")
        self.assertEqual(self.archived(), [])

    def test_symlinked_sibling_and_subagent_are_refused(self):
        cur = self.mk(self.folder / "cur.jsonl")
        target = self.mk(self.ext / "elsewhere" / "target.jsonl", "outside\n")
        (self.folder / "link.jsonl").symlink_to(target)
        sd = self.folder / "cur" / "subagents"
        sd.mkdir(parents=True)
        (sd / "linked-agent.jsonl").symlink_to(target)
        self.run_hook(cur)
        self.assertEqual(self.archived(), ["cur.jsonl"])

    def test_source_inside_brain_is_refused(self):
        inside = self.b.root / "journal" / "stash"
        cur = self.mk(inside / "cur.jsonl", "inside\n")
        self.mk(inside / "sib.jsonl", age=5000)
        rc, out, _ = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), "")
        self.assertEqual(self.archived(), [])

    def test_folder_symlinked_into_brain_is_refused(self):
        real = self.b.root / "journal" / "stash2"
        self.mk(real / "cur.jsonl")
        dirlink = self.ext / "dirlink"
        dirlink.symlink_to(real, target_is_directory=True)
        self.run_hook(dirlink / "cur.jsonl")
        self.assertEqual(self.archived(), [])
        # positive control: a working hook archives a good source in the same setup
        self.run_hook(self.mk(self.folder / "good.jsonl"))
        self.assertEqual(self.archived(), ["good.jsonl"])

    # ---- 5. bad transcript_path still prunes ---------------------------

    def test_bad_transcript_path_copies_nothing_but_prunes(self):
        for name, val in (("missing key", None), ("number", 123), ("list", ["a.jsonl"]), ("null", "NULL"),
                          ("nonexistent", str(self.folder / "nope.jsonl")), ("directory", str(self.folder)),
                          ("empty", "")):
            with self.subTest(name):
                self.reset_archive()
                self.mk(self.folder / "good-sibling.jsonl", age=5000)
                old = self.mk(self.A / "s" / "old.jsonl", age=100 * self.DAY)
                keep = self.mk(self.A / "s" / "keep.jsonl", age=1 * self.DAY)
                payload = {"session_id": "s", "hook_event_name": "SessionEnd", "cwd": str(self.b.root)}
                if name != "missing key":
                    payload["transcript_path"] = None if val == "NULL" else val
                rc, out, _ = self.run_hook(None, raw=json.dumps(payload))
                self.assertEqual(rc, 0)
                self.assertEqual(out.strip(), "")
                self.assertFalse(old.exists())
                self.assertTrue(keep.exists())
                self.assertEqual(self.archived(), ["s/keep.jsonl"])

    def test_garbage_stdin_exits_zero_with_at_most_a_brain_notice(self):
        rc, out, _ = self.run_hook(None, raw="this is not json")
        self.assertEqual(rc, 0)
        if out.strip():
            self.assertTrue(json.loads(out)["systemMessage"].startswith("⚠️ brain transcripts:"))

    # ---- 6. prune ------------------------------------------------------

    def test_default_retention_is_90_days_with_boundary(self):
        self.set_cfg(None, absent=True)  # the default, whatever the host brain's own config says
        old = self.mk(self.A / "a" / "b" / "old.jsonl", age=91 * self.DAY)
        young = self.mk(self.A / "a" / "young.jsonl", age=89 * self.DAY)
        top = self.mk(self.A / "top-old.jsonl", age=200 * self.DAY)
        self.run_hook(self.mk(self.folder / "cur.jsonl"))
        self.assertFalse(old.exists())
        self.assertFalse(top.exists())
        self.assertTrue(young.exists())

    def test_retention_days_custom(self):
        self.set_cfg({"retention_days": 5})
        gone = self.mk(self.A / "s" / "six.jsonl", age=6 * self.DAY)
        kept = self.mk(self.A / "s" / "four.jsonl", age=4 * self.DAY)
        self.run_hook(self.mk(self.folder / "cur.jsonl"))
        self.assertFalse(gone.exists())
        self.assertTrue(kept.exists())

    def test_retention_zero_keeps_everything(self):
        self.set_cfg({"retention_days": 0})
        ancient = self.mk(self.A / "s" / "ancient.jsonl", age=3000 * self.DAY)
        self.run_hook(self.mk(self.folder / "cur.jsonl"))
        self.assertTrue(ancient.exists())
        self.assertTrue((self.A / "cur.jsonl").is_file())  # positive control: the hook ran
        self.set_cfg({"retention_days": 90})  # same file is pruned under a positive retention
        self.run_hook(self.mk(self.folder / "cur.jsonl"))
        self.assertFalse(ancient.exists())

    def test_retention_invalid_values_fall_back_to_90(self):
        for val in (-1, 1.5, 2.0, "7", True, None, [], {}):
            with self.subTest(retention=val):
                self.reset_archive()
                self.set_cfg({"retention_days": val})
                kept = self.mk(self.A / "s" / "thirty.jsonl", age=30 * self.DAY)
                gone = self.mk(self.A / "s" / "onetwenty.jsonl", age=120 * self.DAY)
                self.run_hook(self.mk(self.folder / "cur.jsonl"))
                self.assertTrue(kept.exists())
                self.assertFalse(gone.exists())

    def test_empty_folders_removed_deepest_first_but_not_archive_root(self):
        self.mk(self.A / "x" / "y" / "z" / "old.jsonl", age=100 * self.DAY)
        (self.A / "already-empty").mkdir(parents=True, exist_ok=True)
        keep = self.mk(self.A / "k" / "sub" / "new.jsonl", age=1 * self.DAY)
        self.set_cfg({"enabled": False})
        self.run_hook(None, raw=json.dumps({"session_id": "s", "hook_event_name": "SessionEnd",
                                            "cwd": str(self.b.root)}))
        self.assertFalse((self.A / "x").exists())
        self.assertFalse((self.A / "already-empty").exists())
        self.assertTrue(keep.exists())
        self.assertTrue(self.A.is_dir())

    def test_empty_folders_kept_when_retention_is_zero(self):
        self.set_cfg({"retention_days": 0})
        (self.A / "empty").mkdir(parents=True)
        self.run_hook(self.mk(self.folder / "cur.jsonl"))
        self.assertTrue((self.A / "empty").is_dir())
        self.assertEqual(self.archived(), ["cur.jsonl"])  # positive control: the hook ran and copied

    def test_archive_missing_is_not_an_error(self):
        self.assertFalse(self.A.exists())
        rc, out, err = self.run_hook(self.folder / "nope.jsonl")
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), "")

    def test_stale_tmp_files_deleted_whatever_the_retention(self):
        for retention in (0, 90):
            with self.subTest(retention=retention):
                self.reset_archive()
                self.set_cfg({"retention_days": retention})
                stale = self.mk(self.A / ".abc.tmp", age=2 * 3600)
                stale_nested = self.mk(self.A / "s" / "subagents" / ".zzz.tmp", age=3 * 3600)
                fresh = self.mk(self.A / ".fresh.tmp", age=600)
                plain_tmp = self.mk(self.A / "plain.tmp", age=5 * 3600)
                dot_other = self.mk(self.A / ".x.part", age=5 * 3600)
                keeper = self.mk(self.A / "s" / "subagents" / "keep.jsonl", age=3600)
                self.run_hook(self.mk(self.folder / "cur.jsonl"))
                self.assertFalse(stale.exists())
                self.assertFalse(stale_nested.exists())
                self.assertTrue(fresh.exists())
                self.assertTrue(plain_tmp.exists())
                self.assertTrue(dot_other.exists())
                self.assertTrue(keeper.exists())

    # ---- 7. output -----------------------------------------------------

    def test_failure_message_counts_unreadable_sources_and_continues(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        cur = self.mk(self.folder / "a-cur.jsonl")
        for n in ("b1", "b2"):
            p = self.mk(self.folder / f"{n}.jsonl", "unreadable-content-marker\n", age=5000)
            os.chmod(p, 0)
            self.addCleanup(os.chmod, p, 0o644)
        self.mk(self.folder / "c-ok.jsonl", "fine\n", age=6000)
        rc, out, err = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"systemMessage": "⚠️ brain transcripts: 2 file non archiviati."})
        self.assertEqual(self.archived(), ["a-cur.jsonl", "c-ok.jsonl"])
        leftovers = [p for p in self.A.rglob("*") if p.name.startswith(".")]
        self.assertEqual(leftovers, [])
        self.assertNotIn("unreadable-content-marker", out + err)
        self.assertNotIn(str(self.folder), out + err)

    def test_failure_message_for_single_failure_on_current(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        cur = self.mk(self.folder / "cur.jsonl")
        os.chmod(cur, 0)
        self.addCleanup(os.chmod, cur, 0o644)
        self.mk(self.folder / "sib.jsonl", "ok\n", age=5000)
        rc, out, _ = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"systemMessage": "⚠️ brain transcripts: 1 file non archiviati."})
        self.assertEqual(self.archived(), ["sib.jsonl"])

    def test_success_never_prints_content_or_paths(self):
        marker = "MARKER-CONTENT-" + "q" * 12
        cur = self.mk(self.folder / "cur.jsonl", f"{marker} {self.SECRET}\n")
        self.mk(self.folder / "cur" / "subagents" / "ag.jsonl", f"{marker}\n")
        rc, out, err = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "")
        for bad in (marker, self.SECRET, str(self.folder), str(self.A)):
            self.assertNotIn(bad, out + err)

    # ---- 7b. rulings (spec 2.6) ----------------------------------------

    INTERNAL = re.compile(r"^⚠️ brain transcripts: errore interno \(\w+\)\.$")

    def internal_message(self, out):
        msg = json.loads(out)
        self.assertEqual(list(msg), ["systemMessage"])
        self.assertRegex(msg["systemMessage"], self.INTERNAL)

    def test_ruling1_current_subagents_attempted_even_after_deadline(self):
        cur = self.mk(self.folder / "cur.jsonl")
        self.mk(self.folder / "cur" / "subagents" / "a1.jsonl", "sub\n")
        self.mk(self.folder / "sib.jsonl", age=5000)
        self.mk(self.folder / "sib" / "subagents" / "s1.jsonl", age=5000)
        self.set_cfg({"sweep_seconds": 1e-9})
        self.run_hook(cur)
        self.assertEqual(self.archived(), ["cur.jsonl", "cur/subagents/a1.jsonl"])

    def test_ruling2_pem_block_in_one_json_string_is_gone(self):
        body = "MIIBVgIBADANBgkqhkiG9w0BAQEFAASCAUAwggE8AgEAAkEAq7BFUpkGp3"
        line = ('{"type":"user","text":"keep this words '
                '-----BEGIN ' + 'PRIVATE KEY-----\\n' + body + '\\nQUJDREVGRw==\\n-----END PRIVATE KEY-----\\n'
                ' and this tail"}\n')
        cur = self.mk(self.folder / "cur.jsonl", data=line.encode("utf-8"))
        self.run_hook(cur)
        raw = (self.A / "cur.jsonl").read_text(encoding="utf-8")
        for gone in (body, "QUJDREVGRw==","END PRIVATE KEY"):
            self.assertNotIn(gone, raw)
        self.assertIn("keep this words ", raw)
        self.assertIn(" and this tail", raw)
        self.assertTrue(raw.endswith('"}\n'))
        self.assertIn("[redacted:private-key]", raw)

    def test_ruling2_pem_split_over_real_lines_redacts_the_begin_line(self):
        data = ("-----BEGIN " + "PRIVATE KEY-----\nMIIBVgIBADANBgkq\n-----END PRIVATE KEY-----\n").encode("utf-8")
        cur = self.mk(self.folder / "cur.jsonl", data=data)
        self.run_hook(cur)
        raw = (self.A / "cur.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("BEGIN PRIVATE KEY", raw)
        self.assertIn("[redacted:private-key]", raw)
        self.assertEqual(raw.count("\n"), 3)

    def test_ruling3_archive_path_is_a_regular_file(self):
        self.A.parent.mkdir(parents=True, exist_ok=True)
        self.A.write_text("not a folder\n", encoding="utf-8")
        cur = self.mk(self.folder / "cur.jsonl")
        self.mk(self.folder / "sib.jsonl", age=5000)
        rc, out, err = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.internal_message(out)
        self.assertTrue(self.A.is_file())
        self.assertEqual(self.A.read_text(encoding="utf-8"), "not a folder\n")
        self.assertNotIn(str(self.folder), out + err)

    def test_ruling3_folder_under_archive_failing_counts_for_that_source(self):
        self.A.mkdir(parents=True)
        (self.A / "cur").write_text("a file where the subagents parent should be\n", encoding="utf-8")
        cur = self.mk(self.folder / "cur.jsonl")
        self.mk(self.folder / "cur" / "subagents" / "a1.jsonl")
        self.mk(self.folder / "sib.jsonl", age=5000)
        rc, out, _ = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"systemMessage": "⚠️ brain transcripts: 1 file non archiviati."})
        self.assertEqual(self.archived(), ["cur", "cur.jsonl", "sib.jsonl"])

    def test_ruling4_symlinked_subagents_folder_or_stem_folder_is_not_read(self):
        outside = self.ext / "outside-agents"
        self.mk(outside / "ag.jsonl", "outside\n")
        a = self.mk(self.folder / "a.jsonl")
        (self.folder / "a").mkdir()
        (self.folder / "a" / "subagents").symlink_to(outside, target_is_directory=True)
        b = self.mk(self.folder / "b.jsonl")
        stem_real = self.ext / "real-stem"
        self.mk(stem_real / "subagents" / "ag.jsonl", "outside\n")
        (self.folder / "b").symlink_to(stem_real, target_is_directory=True)
        for cur in (a, b):
            with self.subTest(cur.name):
                self.reset_archive()
                rc, out, _ = self.run_hook(cur)
                self.assertEqual(rc, 0)
                self.assertEqual(out.strip(), "")
                self.assertEqual(self.archived(), ["a.jsonl", "b.jsonl"])

    def test_ruling6_unparseable_config_ends_with_internal_error_and_does_nothing(self):
        old = self.mk(self.A / "s" / "old.jsonl", age=200 * self.DAY)
        cur = self.mk(self.folder / "cur.jsonl")
        p = self.b.root / ".brain" / "config.md"
        t = p.read_text(encoding="utf-8")
        m = re.search(r"(```json brain-config\n)(.*?)(\n```)", t, re.S)
        p.write_text(t[:m.start(2)] + "{ this is : not json" + t[m.end(2):], encoding="utf-8")
        rc, out, err = self.run_hook(cur)
        self.assertEqual(rc, 0)
        self.internal_message(out)
        self.assertTrue(old.exists())
        self.assertEqual(self.archived(), ["s/old.jsonl"])

    # ---- 8. kit --------------------------------------------------------

    def test_settings_registers_hook_on_session_end_in_its_own_group(self):
        conf = json.loads((SRC / ".claude" / "settings.json").read_text(encoding="utf-8"))
        groups = [g for g in conf["hooks"]["SessionEnd"]
                  if any(h.get("command") == self.COMMAND for h in g.get("hooks", []))]
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["hooks"]), 1)
        self.assertEqual(groups[0]["hooks"][0].get("timeout"), 15)
        self.assertEqual(groups[0]["hooks"][0].get("type"), "command")

    @unittest.skipUnless((SRC / "projects/brain-system/init-prompt-v0/kernel").is_dir(), "kernel source: master only")
    def test_company_profile_keeps_transcripts_on(self):
        p = SRC / "projects/brain-system/init-prompt-v0/kernel/profiles/company/config.merge.json"
        conf = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(conf.get("transcripts"), {"enabled": True})
        self.assertEqual(conf.get("profile"), "company")  # existing: the rest of the merge file stays

    @unittest.skipUnless((SRC / "projects/brain-system/init-prompt-v0/kernel").is_dir(), "kernel source: master only")
    def test_stability_doc_exists_and_readme_links_it(self):
        d = SRC / "projects/brain-system/init-prompt-v0/kernel/overrides"
        self.assertTrue((d / "STABILITY.md").is_file())
        self.assertIn("STABILITY.md", (d / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
