"""Extra (mutation-audit) tests for the transcript archive library (task transcript-archive).

Requirement: projects/brain-system/init-prompt-v0/proposals/item-22-transcripts-spec.md
(2.2 copy, 2.4 prune, 2.6 rulings 5, 7, 8). Direct unit tests of `_lib/transcripts.py`: fast, no subprocess.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_transcript_archive_extra.py -v
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

LIB = Path(__file__).resolve().parents[3] / ".claude" / "hooks" / "_lib"
sys.path.insert(0, str(LIB))

import observations  # noqa: E402
import transcripts  # noqa: E402

DAY = 86400


def secrets():
    """(name, text) pairs: a line holding only that trigger's secret."""
    return [
        ("private-key", "x -----BEGIN " + "PRIVATE KEY----- y"),
        ("private-key", "x -----BEGIN RSA " + "PRIVATE KEY----- y"),
        ("aws-access-key", "id AKIA" + "A" * 16 + " end"),
        ("aws-access-key", "id ASIA" + "B" * 16 + " end"),
        ("anthropic-key", "k sk-ant-" + "a" * 30),
        ("sk-style-key", "k sk-" + "b" * 40),
        ("github-token", "t ghp_" + "a" * 36),
        ("github-token", "t gho_" + "a" * 36),
        ("github-token", "t ghu_" + "a" * 36),
        ("github-token", "t ghs_" + "a" * 36),
        ("github-token", "t ghr_" + "a" * 36),
        ("github-token", "t github_pat_" + "a" * 60),
        ("slack-token", "t xo" + "xb-1234567890ab"),
        ("google-api-key", "t AIza" + "a" * 35 + " e"),
        ("jwt", "t eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 12),
        ("secret-assignment", "api_key" + "=abcdef1234567890abcd"),
        ("secret-assignment", "API_KEY" + "=abcdef1234567890abcd"),
        ("secret-assignment", "client_secret" + ": abcdef1234567890abcd"),
        ("secret-assignment", "SECRET" + "=abcdef1234567890abcd"),
        ("secret-assignment", "password" + "=abcdef1234567890abcd"),
        ("secret-assignment", "PASSWD" + "=abcdef1234567890abcd"),
        ("secret-assignment", "auth_token" + "=abcdef1234567890abcd"),
        ("secret-assignment", "ACCESS-TOKEN" + "=abcdef1234567890abcd"),
    ]


class RedactEquivalenceTests(unittest.TestCase):
    """Spec 2.6 ruling 8: the fast redact equals observations.redact(text, NO_LIMIT)."""

    def test_each_secret_alone_is_redacted_exactly_as_observations_does(self):
        for name, text in secrets():
            with self.subTest(name=name, text=text):
                want = observations.redact(text, observations.NO_LIMIT)
                self.assertIn(f"[redacted:{name}]", want)  # the case is not vacuous
                self.assertEqual(transcripts.redact(text), want)

    def test_line_holding_every_assignment_trigger_word_is_still_redacted(self):
        text = "api_key" + "=abcdef1234567890abcd secret passw token"
        want = observations.redact(text, observations.NO_LIMIT)
        self.assertIn("[redacted:secret-assignment]", want)
        self.assertEqual(transcripts.redact(text), want)

    def test_pem_block_on_one_line_equals_observations(self):
        text = ('{"t":"a -----BEGIN ' + 'PRIVATE KEY-----\\nMIIBVgIBADANBg\\n-----END PRIVATE KEY-----\\n tail"}')
        want = observations.redact(text, observations.NO_LIMIT)
        self.assertIn("[redacted:private-key]", want)
        self.assertEqual(transcripts.redact(text), want)

    def test_several_secrets_on_one_line(self):
        text = "a sk-ant-" + "a" * 30 + " b AKIA" + "C" * 16 + " c ghp_" + "d" * 36
        want = observations.redact(text, observations.NO_LIMIT)
        self.assertEqual(transcripts.redact(text), want)
        for name in ("anthropic-key", "aws-access-key", "github-token"):
            self.assertIn(f"[redacted:{name}]", want)

    def test_lines_without_secrets_are_unchanged(self):
        for text in ("", "plain words", "sk-short", "the api is fine", "token", "eyJ", "AKIA123"):
            with self.subTest(text=text):
                self.assertEqual(transcripts.redact(text), text)
                self.assertEqual(observations.redact(text, observations.NO_LIMIT), text)

    def test_patient_patterns_are_applied_when_installed(self):
        class Fake:
            @staticmethod
            def redact(text):
                return text.replace("PATIENT-X", "[p]")

        with mock.patch.object(observations, "patient_patterns", Fake):
            self.assertEqual(transcripts.redact("see PATIENT-X now"), "see [p] now")
        with mock.patch.object(observations, "patient_patterns", None):
            self.assertEqual(transcripts.redact("see PATIENT-X now"), "see PATIENT-X now")


class SettingsTests(unittest.TestCase):
    def test_defaults(self):
        for cfg in ({}, {"transcripts": None}, {"transcripts": "x"}, {"transcripts": []}, {"transcripts": {}}):
            with self.subTest(cfg=cfg):
                s = transcripts.settings(cfg)
                self.assertEqual(s, {"enabled": True, "retention_days": 90, "sweep_seconds": 8.0})
                self.assertIsInstance(s["sweep_seconds"], float)

    def test_valid_values(self):
        s = transcripts.settings({"transcripts": {"enabled": True, "retention_days": 1, "sweep_seconds": 2}})
        self.assertEqual(s, {"enabled": True, "retention_days": 1, "sweep_seconds": 2.0})
        self.assertEqual(transcripts.settings({"transcripts": {"retention_days": 0}})["retention_days"], 0)
        self.assertEqual(transcripts.settings({"transcripts": {"sweep_seconds": 0.5}})["sweep_seconds"], 0.5)

    def test_invalid_values(self):
        for v in (-1, 1.5, True, False, "3", None, [], {}):
            with self.subTest(retention=v):
                self.assertEqual(transcripts.settings({"transcripts": {"retention_days": v}})["retention_days"], 90)
        for v in (0, -2, 0.0, -0.5, True, False, "3", None, [], {}):
            with self.subTest(sweep=v):
                self.assertEqual(transcripts.settings({"transcripts": {"sweep_seconds": v}})["sweep_seconds"], 8.0)

    def test_enabled_only_for_json_true(self):
        for v in (False, "yes", 1, None, 0, "true", [], {}):
            with self.subTest(enabled=v):
                self.assertFalse(transcripts.settings({"transcripts": {"enabled": v}})["enabled"])
        self.assertTrue(transcripts.settings({"transcripts": {"enabled": True}})["enabled"])


class LibBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tr-extra-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "brain"
        self.root.mkdir()
        self.ext = self.tmp / "ext"
        self.ext.mkdir()
        self.A = transcripts.archive_dir(self.root)

    def mk(self, path, text="line\n", age=3600):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.age(path, age)
        return path

    def age(self, path, seconds):
        ns = time.time_ns() - int(seconds * 10 ** 9) - 123456789
        os.utime(path, ns=(ns, ns))

    def files(self):
        if not self.A.is_dir():
            return []
        return sorted(str(p.relative_to(self.A)) for p in self.A.rglob("*") if p.is_file())

    def run_archive(self, cur, cfg=None, started=None):
        return transcripts.archive(self.root, cfg or {}, str(cur),
                                   time.monotonic() if started is None else started)


class ArchiveTests(LibBase):
    def test_return_values_are_integers_zero_when_nothing_fails(self):
        cur = self.mk(self.ext / "cur.jsonl")
        self.assertEqual(self.run_archive(cur), 0)
        self.assertEqual(transcripts.archive(self.root, {"transcripts": {"enabled": False}}, str(cur), 0.0), 0)
        for bad in (None, 5, "", str(self.ext / "nope.jsonl"), str(self.ext)):
            with self.subTest(bad=bad):
                self.assertEqual(transcripts.archive(self.root, {}, bad, 0.0), 0)

    def test_failures_are_counted(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        cur = self.mk(self.ext / "cur.jsonl")
        for n in ("b1", "b2", "b3"):
            p = self.mk(self.ext / f"{n}.jsonl", age=5000)
            os.chmod(p, 0)
            self.addCleanup(os.chmod, p, 0o644)
        self.assertEqual(self.run_archive(cur), 3)

    def test_archive_folder_is_private(self):
        cur = self.mk(self.ext / "cur.jsonl")
        self.A.mkdir(parents=True)
        os.chmod(self.A, 0o755)
        self.run_archive(cur)
        self.assertEqual(os.stat(self.A).st_mode & 0o777, 0o700)

    def test_ruling7_source_older_than_retention_is_not_copied(self):
        cur = self.mk(self.ext / "cur.jsonl", age=100 * DAY)
        self.mk(self.ext / "old-sib.jsonl", age=120 * DAY)
        self.mk(self.ext / "young-sib.jsonl", age=89 * DAY)
        self.mk(self.ext / "young-sib" / "subagents" / "a.jsonl", age=10 * DAY)
        self.mk(self.ext / "young-sib" / "subagents" / "b.jsonl", age=95 * DAY)
        self.assertEqual(self.run_archive(cur), 0)
        self.assertEqual(self.files(), ["young-sib.jsonl", "young-sib/subagents/a.jsonl"])

    def test_ruling7_custom_and_zero_retention(self):
        cur = self.mk(self.ext / "cur.jsonl", age=2 * DAY)
        self.mk(self.ext / "s1.jsonl", age=DAY // 2)
        self.mk(self.ext / "cur" / "subagents" / "a.jsonl", age=3 * DAY)
        self.run_archive(cur, {"transcripts": {"retention_days": 1}})
        self.assertEqual(self.files(), ["s1.jsonl"])
        shutil.rmtree(self.A)
        self.run_archive(cur, {"transcripts": {"retention_days": 0}})
        self.assertEqual(self.files(), ["cur.jsonl", "cur/subagents/a.jsonl", "s1.jsonl"])

    def test_ruling7_boundary_is_exactly_retention_days(self):
        cur = self.mk(self.ext / "cur.jsonl", age=DAY + 0.3)
        self.mk(self.ext / "sib.jsonl", age=DAY - 60)
        self.run_archive(cur, {"transcripts": {"retention_days": 1}})
        self.assertEqual(self.files(), ["sib.jsonl"])

    def test_ruling7_old_current_does_not_stop_young_siblings(self):
        cur = self.mk(self.ext / "cur.jsonl", age=200 * DAY)
        self.mk(self.ext / "sib.jsonl", age=DAY)
        self.run_archive(cur)
        self.assertEqual(self.files(), ["sib.jsonl"])

    def test_sweep_deadline_checked_before_each_sibling(self):
        cur = self.mk(self.ext / "cur.jsonl")
        self.mk(self.ext / "cur" / "subagents" / "a.jsonl")
        self.mk(self.ext / "sib.jsonl", age=5000)
        late = time.monotonic() - 100
        self.run_archive(cur, {"transcripts": {"sweep_seconds": 8}}, started=late)
        self.assertEqual(self.files(), ["cur.jsonl", "cur/subagents/a.jsonl"])
        shutil.rmtree(self.A)
        self.run_archive(cur, {"transcripts": {"sweep_seconds": 8}})
        self.assertEqual(self.files(), ["cur.jsonl", "cur/subagents/a.jsonl", "sib.jsonl"])

    def test_sweep_deadline_with_default_seconds(self):
        cur = self.mk(self.ext / "cur.jsonl")
        self.mk(self.ext / "sib.jsonl", age=5000)
        self.run_archive(cur, {}, started=time.monotonic() - 7)  # inside the default 8 s
        self.assertEqual(self.files(), ["cur.jsonl", "sib.jsonl"])
        shutil.rmtree(self.A)
        self.run_archive(cur, {}, started=time.monotonic() - 9)  # past it
        self.assertEqual(self.files(), ["cur.jsonl"])


class CopyTests(LibBase):
    def test_copy_return_value_modes_and_times(self):
        src = self.mk(self.ext / "cur.jsonl", "alpha\n")
        a_ns, m_ns = 1_700_000_000_111_111_111, 1_700_000_005_222_222_222
        os.utime(src, ns=(a_ns, m_ns))
        dest = self.A / "x" / "y" / "cur.jsonl"
        self.assertIs(transcripts.copy(src, dest, self.A), True)
        st = dest.stat()
        self.assertEqual(st.st_mtime_ns, m_ns)
        self.assertEqual(st.st_atime_ns, a_ns)
        self.assertEqual(st.st_mode & 0o777, 0o600)
        for d in (self.A, self.A / "x", self.A / "x" / "y"):
            self.assertEqual(os.stat(d).st_mode & 0o777, 0o700)
        self.assertIs(transcripts.copy(src, dest, self.A), False)
        self.assertEqual(sorted(p.name for p in dest.parent.iterdir()), ["cur.jsonl"])  # no temp file left

    def test_line_ends_and_spacing_are_kept(self):
        data = "a  \r\n\nb\rc\n  d  \n\r\nlast  "
        src = self.ext / "cur.jsonl"
        src.write_bytes(data.encode("utf-8"))
        self.age(src, 100)
        transcripts.copy(src, self.A / "cur.jsonl", self.A)
        self.assertEqual((self.A / "cur.jsonl").read_bytes(), data.encode("utf-8"))

    def test_secret_before_line_end_is_redacted_and_end_kept(self):
        secret = "sk-ant-" + "z" * 30
        src = self.mk(self.ext / "cur.jsonl", f"k {secret}\r\nn {secret}\nlast {secret}")
        transcripts.copy(src, self.A / "cur.jsonl", self.A)
        got = (self.A / "cur.jsonl").read_bytes().decode("utf-8")
        self.assertEqual(got, "k [redacted:anthropic-key]\r\nn [redacted:anthropic-key]\nlast [redacted:anthropic-key]")

    def test_failure_while_writing_leaves_no_temp_file_and_no_destination(self):
        src = self.mk(self.ext / "cur.jsonl")
        with mock.patch.object(transcripts, "redact", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                transcripts.copy(src, self.A / "cur.jsonl", self.A)
        self.assertEqual(list(self.A.iterdir()), [])

    def test_replacing_an_existing_destination(self):
        src = self.mk(self.ext / "cur.jsonl", "new\n")
        dest = self.mk(self.A / "cur.jsonl", "old\n")
        os.chmod(dest, 0o644)
        self.assertIs(transcripts.copy(src, dest, self.A), True)
        self.assertEqual(dest.read_text(encoding="utf-8"), "new\n")
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)


class SelectionTests(LibBase):
    def test_siblings_newest_first_and_filtered(self):
        cur = self.mk(self.ext / "cur.jsonl", age=10)
        self.mk(self.ext / "b.jsonl", age=3000)
        self.mk(self.ext / "a.jsonl", age=9000)
        self.mk(self.ext / "c.jsonl", age=100)
        self.mk(self.ext / "d.txt", age=50)
        self.mk(self.ext / "bad name.jsonl", age=60)
        (self.ext / "dir.jsonl").mkdir()
        got = [p.name for p in transcripts.siblings(cur, self.root)]
        self.assertEqual(got, ["c.jsonl", "b.jsonl", "a.jsonl"])

    def test_siblings_of_a_missing_folder_is_empty(self):
        self.assertEqual(transcripts.siblings(self.ext / "nope" / "cur.jsonl", self.root), [])

    def test_subagents_sorted_filtered_and_not_recursive(self):
        src = self.mk(self.ext / "cur.jsonl")
        sd = self.ext / "cur" / "subagents"
        for n in ("b.jsonl", "a.jsonl", "c.jsonl"):
            self.mk(sd / n)
        self.mk(sd / "x.txt")
        self.mk(sd / "deep" / "z.jsonl")
        self.mk(sd / ".h.jsonl")
        got = [p.name for p in transcripts.subagents(src, self.root)]
        self.assertEqual(got, ["a.jsonl", "b.jsonl", "c.jsonl"])
        self.assertEqual(transcripts.subagents(self.mk(self.ext / "none.jsonl"), self.root), [])

    def test_with_subagents_yields_current_first_then_subagents(self):
        src = self.mk(self.ext / "cur.jsonl")
        self.mk(self.ext / "cur" / "subagents" / "a.jsonl")
        got = list(transcripts._with_subagents(src, self.root, self.A))
        self.assertEqual(got, [(src, self.A / "cur.jsonl"),
                               (self.ext / "cur" / "subagents" / "a.jsonl", self.A / "cur" / "subagents" / "a.jsonl")])

    def test_symlinked_stem_or_subagents_folder_gives_no_subagents(self):
        outside = self.ext / "outside"
        self.mk(outside / "subagents" / "ag.jsonl")
        self.mk(outside / "ag2.jsonl")
        a = self.mk(self.ext / "a.jsonl")
        (self.ext / "a").mkdir()
        (self.ext / "a" / "subagents").symlink_to(outside, target_is_directory=True)
        b = self.mk(self.ext / "b.jsonl")
        (self.ext / "b").symlink_to(outside, target_is_directory=True)
        c = self.mk(self.ext / "c.jsonl")
        (self.ext / "c").mkdir()  # real stem folder without subagents
        for src in (a, b, c):
            with self.subTest(src.name):
                self.assertEqual(transcripts.subagents(src, self.root), [])

    def test_oserror_paths_give_false_and_empty(self):
        ok = self.mk(self.ext / "ok.jsonl")
        self.mk(self.ext / "ok" / "subagents" / "a.jsonl")
        with mock.patch.object(Path, "is_symlink", side_effect=OSError("x")):
            self.assertIs(transcripts.eligible(ok, self.root), False)
        with mock.patch.object(Path, "is_dir", side_effect=OSError("x")):
            self.assertEqual(transcripts.subagents(ok, self.root), [])
        with mock.patch.object(Path, "iterdir", side_effect=OSError("x")):
            self.assertEqual(transcripts.siblings(ok, self.root), [])

    def test_sibling_whose_mtime_cannot_be_read_sorts_last(self):
        cur = self.mk(self.ext / "cur.jsonl")
        self.mk(self.ext / "good.jsonl", age=100)
        self.mk(self.ext / "bad.jsonl", age=50)
        real = Path.stat
        calls = {"n": 0}

        def flaky(self_, *a, **k):
            if self_.name == "bad.jsonl":
                calls["n"] += 1
                raise OSError("gone")
            return real(self_, *a, **k)

        # Up to Python 3.13 Path.is_file() calls Path.stat too, so eligibility is settled apart:
        # with it fixed, only the sort key calls Path.stat here, on every Python version.
        names = {"good.jsonl", "bad.jsonl"}
        with mock.patch.object(transcripts, "eligible", lambda p, root: p.name in names), \
                mock.patch.object(Path, "stat", flaky):
            got = [p.name for p in transcripts.siblings(cur, self.root)]
        self.assertEqual(got, ["good.jsonl", "bad.jsonl"])
        self.assertGreater(calls["n"], 0)  # the sort key did meet the unreadable mtime

    def test_eligible(self):
        ok = self.mk(self.ext / "ok.jsonl")
        self.assertTrue(transcripts.eligible(ok, self.root))
        self.assertIs(transcripts.eligible(self.ext / "missing.jsonl", self.root), False)
        self.assertIs(transcripts.eligible(self.mk(self.ext / ".h.jsonl"), self.root), False)
        self.assertIs(transcripts.eligible(self.mk(self.root / "in.jsonl"), self.root), False)
        link = self.ext / "link.jsonl"
        link.symlink_to(ok)
        self.assertIs(transcripts.eligible(link, self.root), False)


class PruneTests(LibBase):
    def test_returns_none_and_missing_archive_is_fine(self):
        self.assertIsNone(transcripts.prune(self.root, {}))
        self.A.mkdir(parents=True)
        self.assertIsNone(transcripts.prune(self.root, {}))

    def test_default_retention_boundary(self):
        old = self.mk(self.A / "o.jsonl", age=90 * DAY + 0.3)
        young = self.mk(self.A / "y.jsonl", age=90 * DAY - 3600)
        transcripts.prune(self.root, {})
        self.assertFalse(old.exists())
        self.assertTrue(young.exists())

    def test_custom_retention_and_zero(self):
        old = self.mk(self.A / "o.jsonl", age=2 * DAY + 0.3)
        young = self.mk(self.A / "y.jsonl", age=2 * DAY - 60)
        transcripts.prune(self.root, {"transcripts": {"retention_days": 2}})
        self.assertFalse(old.exists())
        self.assertTrue(young.exists())
        one = self.mk(self.A / "d1" / "one.jsonl", age=1.5 * DAY)
        transcripts.prune(self.root, {"transcripts": {"retention_days": 1}})
        self.assertFalse(one.exists())
        self.assertFalse((self.A / "d1").exists())  # emptied folder goes with retention 1
        keep = self.mk(self.A / "k.jsonl", age=5000 * DAY)
        transcripts.prune(self.root, {"transcripts": {"retention_days": 0}})
        self.assertTrue(keep.exists())

    def test_stale_tmp_boundary_is_one_hour(self):
        for retention in (0, 90):
            with self.subTest(retention=retention):
                stale = self.mk(self.A / ".s.tmp", age=3600.2)
                fresh = self.mk(self.A / ".f.tmp", age=3500)
                plain = self.mk(self.A / "p.tmp", age=7200)
                dotted = self.mk(self.A / ".d.part", age=7200)
                transcripts.prune(self.root, {"transcripts": {"retention_days": retention}})
                self.assertFalse(stale.exists())
                self.assertTrue(fresh.exists())
                self.assertTrue(plain.exists())
                self.assertTrue(dotted.exists())
                for p in (fresh, plain, dotted):
                    p.unlink()

    def test_old_symlink_is_removed_but_not_its_target(self):
        target = self.mk(self.ext / "target.jsonl", age=1000 * DAY)
        self.A.mkdir(parents=True)
        link = self.A / "link.jsonl"
        link.symlink_to(target)
        ns = time.time_ns() - 200 * DAY * 10 ** 9
        os.utime(link, ns=(ns, ns), follow_symlinks=False)
        transcripts.prune(self.root, {})
        self.assertFalse(link.is_symlink())
        self.assertTrue(target.exists())

    def test_empty_folders_removed_deepest_first_only_with_retention(self):
        self.mk(self.A / "x" / "y" / "z" / "old.jsonl", age=100 * DAY)
        (self.A / "e" / "f").mkdir(parents=True)
        keep = self.mk(self.A / "k" / "n.jsonl", age=DAY)
        transcripts.prune(self.root, {})
        self.assertFalse((self.A / "x").exists())
        self.assertFalse((self.A / "e").exists())
        self.assertTrue(keep.exists())
        self.assertTrue(self.A.is_dir())
        (self.A / "e2").mkdir()
        transcripts.prune(self.root, {"transcripts": {"retention_days": 0}})
        self.assertTrue((self.A / "e2").is_dir())


if __name__ == "__main__":
    unittest.main()
