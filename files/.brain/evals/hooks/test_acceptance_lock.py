"""Acceptance tests for acceptance_lock.py (rb-203, rb-062), written from the requirement
projects/studies/rb/rb-203-062-acceptance-lock-spec.md before the script exists.

Run: python3 -m unittest discover -s .brain/evals/hooks -p test_acceptance_lock.py -v
Synthetic roots under the temp folder only. Everything but the imports and SRC/PY lives
inside the one class, so locking that class also locks the fixtures and helpers.
"""
from __future__ import annotations

import hashlib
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

SRC = Path(__file__).resolve().parents[3]
PY = sys.executable


class AcceptanceLockScriptTests(unittest.TestCase):
    SCRIPT = SRC / ".claude/skills/brain-lint/scripts/acceptance_lock.py"
    TASK_RE = r"[a-z0-9][a-z0-9-]{0,63}"
    KINDS = {"missing-file", "missing-class", "changed", "rubric-missing", "rubric-changed"}
    FILE = "tests/test_x.py"
    OTHER = "tests/sub/test_y.py"
    RUB = "acc/rubric.md"
    ALPHA = "tests/test_x.py::AcceptanceAlphaTests"
    BETA = "tests/test_x.py::AcceptanceBetaTests"
    GAMMA = "tests/sub/test_y.py::AcceptanceGammaTests"
    TEST_SRC = (
        "import unittest\n"
        "\n"
        "\n"
        "def helper():\n"
        "    return 1\n"
        "\n"
        "\n"
        "class AcceptanceAlphaTests(unittest.TestCase):\n"
        "    def test_one(self):\n"
        "        self.assertEqual(helper(), 1)\n"
        "\n"
        "    # between the two tests\n"
        "    def test_two(self):\n"
        "        self.assertTrue(True)\n"
        "\n"
        "\n"
        "class AcceptanceBetaTests(unittest.TestCase):\n"
        "    def test_three(self):\n"
        "        self.assertEqual(2, 2)\n"
        "\n"
        "\n"
        "class Outer:\n"
        "    class Inner(unittest.TestCase):\n"
        "        def test_inner(self):\n"
        "            pass\n"
        "\n"
        "\n"
        "NOT_A_CLASS = 'class Ghost(unittest.TestCase): pass'\n"
        "# class Phantom(unittest.TestCase):\n"
    )
    OTHER_SRC = ("import unittest\n\n\nclass AcceptanceGammaTests(unittest.TestCase):\n"
                 "    def test_g(self):\n        self.assertIn(1, [1])\n")
    RUBRIC = "| test | requirement | breaks if |\n|---|---|---|\n| test_one | x | y |\n"

    # ---- fixture and helpers -------------------------------------------------

    def setUp(self):
        self.assertTrue(self.SCRIPT.is_file(), f"{self.SCRIPT} does not exist yet")
        self.base = Path(tempfile.mkdtemp(prefix="acceptance-lock-")).resolve()
        self.root = self.base / "brain"
        self.put(self.FILE, self.TEST_SRC)
        self.put(self.OTHER, self.OTHER_SRC)
        self.put(self.RUB, self.RUBRIC)
        self.put("outside/test_o.py", self.OTHER_SRC, root=self.base)
        self.put("outside/rubric.md", self.RUBRIC, root=self.base)

    def tearDown(self):
        if getattr(self, "base", None):
            shutil.rmtree(self.base, ignore_errors=True)

    def put(self, rel, text, root=None):
        p = (root or self.root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def edit(self, rel, old, new):
        p = self.root / rel
        text = p.read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1, old)
        p.write_text(text.replace(old, new), encoding="utf-8")

    def run_script(self, *args, root=True, cwd=None):
        cmd = [PY, "-B", str(self.SCRIPT), *args]
        if root:
            cmd += ["--root", str(self.root)]
        return subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd or self.base), timeout=120)

    def lock(self, task, *tests, rubric=None, extra=(), **kw):
        args = ["lock", "--task", task, "--rubric", rubric or self.RUB]
        for t in tests:
            args += ["--test", t]
        return self.run_script(*args, *extra, **kw)

    def lock_ok(self, task, *tests, extra=()):
        r = self.lock(task, *(tests or (self.ALPHA,)), extra=extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsInstance(json.loads(r.stdout), dict, r.stdout)
        return r

    def lock_path(self, task):
        return self.root / ".brain/evals/acceptance" / f"{task}.json"

    def verify(self, task=None, **kw):
        return self.run_script("verify", *(["--task", task] if task is not None else []), **kw)

    def verify_json(self, task=None, rc=0, **kw):
        r = self.verify(task, **kw)
        self.assertEqual(r.returncode, rc, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertIsInstance(out, dict, r.stdout)
        self.assertIs(out.get("ok"), rc == 0, out)
        self.assertIsInstance(out.get("problems"), list, out)
        for p in out["problems"]:
            self.assertLessEqual({"task", "path", "kind"}, set(p), p)
            self.assertIn(p["kind"], self.KINDS, p)
        if rc == 0:
            self.assertEqual(out["problems"], [], out)
        return out

    @staticmethod
    def triples(out):
        return sorted((p["task"], p["path"], p["kind"]) for p in out["problems"])

    def snapshot(self):
        snap = {}
        for p in sorted(self.root.rglob("*")):
            snap[p.relative_to(self.root).as_posix()] = None if p.is_dir() else p.read_bytes()
        return snap

    def assert_usage_error(self, r, before):
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertTrue(r.stderr.strip(), "a usage error prints a message to stderr")
        self.assertEqual(self.snapshot(), before, "a usage error writes nothing")

    def assert_iso(self, value):
        self.assertIsInstance(value, str)
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            self.fail(f"not ISO 8601: {value!r}")

    @classmethod
    def strings(cls, obj):
        if isinstance(obj, str):
            yield obj
        elif isinstance(obj, dict):
            for k, v in obj.items():
                yield from cls.strings(k)
                yield from cls.strings(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from cls.strings(v)

    # ---- lock ------------------------------------------------------------------

    def test_lock_records_files_classes_hashes_and_time(self):
        self.lock_ok("t", self.ALPHA, self.GAMMA)
        data = json.loads(self.lock_path("t").read_text(encoding="utf-8"))
        self.assertIsInstance(data, dict)
        self.assert_iso(data.get("created_at"))
        found = list(self.strings(data))
        for needle in (self.FILE, "AcceptanceAlphaTests", self.OTHER, "AcceptanceGammaTests", self.RUB):
            self.assertTrue(any(needle in s for s in found), (needle, data))
        hexes = {h for s in found for h in re.findall(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", s.lower())}
        rubric_hash = hashlib.sha256((self.root / self.RUB).read_bytes()).hexdigest()
        self.assertIn(rubric_hash, hexes, data)
        self.assertGreaterEqual(len(hexes - {rubric_hash}), 2, "one SHA-256 per locked class")

    def test_lock_writes_only_its_lock_file(self):
        before = self.snapshot()
        self.lock_ok("t", self.ALPHA, self.GAMMA)
        after = self.snapshot()
        for rel, content in before.items():
            self.assertEqual(after.get(rel, "gone"), content, rel)
        added = set(after) - set(before)
        self.assertEqual({a for a in added if after[a] is not None}, {".brain/evals/acceptance/t.json"})
        self.assertLessEqual({a for a in added if after[a] is None},
                             {".brain", ".brain/evals", ".brain/evals/acceptance"})

    def test_task_id_rule_over_generated_ids(self):
        rng = random.Random(203062)
        ids = ["a", "0", "9", "a-", "a--b", "z" * 64, "1" + "-" * 63,
               "", "-a", "A", "aB", "a_b", "a.b", "a/b", "../a", "a b", "a\n", "é", "z" * 65]
        while len(ids) < 50:
            alphabet = rng.choice(["abz09-", "abz09-_A. /"])
            n = rng.choice([1, 2, 5, 63, 64, 65, 66])
            ids.append("".join(rng.choice(alphabet) for _ in range(n)))
        for task in dict.fromkeys(ids):
            shutil.rmtree(self.root / ".brain", ignore_errors=True)
            before = self.snapshot()
            r = self.lock(task, self.ALPHA)
            if re.fullmatch(self.TASK_RE, task):
                self.assertEqual(r.returncode, 0, (task, r.stderr))
                names = sorted(p.name for p in (self.root / ".brain/evals/acceptance").iterdir())
                self.assertEqual(names, [task + ".json"], task)
            else:
                with self.subTest(task=task):
                    self.assert_usage_error(r, before)

    def test_absolute_or_escaping_paths_are_usage_errors(self):
        before = self.snapshot()
        cases = [
            (str(self.root / self.RUB), self.ALPHA),
            (self.RUB, str(self.root / self.FILE) + "::AcceptanceAlphaTests"),
            ("../outside/rubric.md", self.ALPHA),
            (self.RUB, "../outside/test_o.py::AcceptanceGammaTests"),
            (self.RUB, "tests/../../outside/test_o.py::AcceptanceGammaTests"),
        ]
        for rubric, test in cases:
            with self.subTest(rubric=rubric, test=test):
                self.assert_usage_error(self.lock("t", test, rubric=rubric), before)
        self.lock_ok("t", self.ALPHA)  # the same call with relative paths inside the root works

    def test_missing_file_or_class_is_usage_error_and_writes_nothing(self):
        before = self.snapshot()
        bad = [("tests/nope.py::AcceptanceAlphaTests",), (self.FILE + "::Missing",),
               (self.FILE + "::Inner",), (self.FILE + "::Outer.Inner",), (self.FILE + "::Ghost",),
               (self.FILE + "::Phantom",), (self.FILE + "::helper",), (self.FILE + "::NOT_A_CLASS",),
               (self.ALPHA, self.FILE + "::Missing"), (self.ALPHA, "tests/nope.py::X")]
        for tests in bad:
            with self.subTest(tests=tests):
                self.assert_usage_error(self.lock("t", *tests), before)
        self.lock_ok("t", self.FILE + "::Outer")  # a top-level class, even if not a TestCase

    def test_existing_lock_is_refused_without_relock(self):
        self.lock_ok("t")
        locked = self.lock_path("t").read_bytes()
        self.edit(self.FILE, "helper(), 1)", "helper(), 2)")
        before = self.snapshot()
        self.assert_usage_error(self.lock("t", self.ALPHA), before)
        self.assert_usage_error(self.lock("t", self.ALPHA, extra=("--reason", "why")), before)
        self.assertEqual(self.lock_path("t").read_bytes(), locked)
        self.assertEqual(self.triples(self.verify_json("t", rc=1)), [("t", self.ALPHA, "changed")])

    def test_relock_needs_a_non_empty_reason(self):
        self.lock_ok("t")
        self.edit(self.FILE, "helper(), 1)", "helper(), 2)")
        before = self.snapshot()
        self.assert_usage_error(self.lock("t", self.ALPHA, extra=("--relock",)), before)
        self.assert_usage_error(self.lock("t", self.ALPHA, extra=("--relock", "--reason", "")), before)
        self.assertEqual(self.triples(self.verify_json("t", rc=1)), [("t", self.ALPHA, "changed")])

    def test_relock_replaces_hashes_and_appends_history(self):
        self.lock_ok("t")
        self.edit(self.FILE, "helper(), 1)", "helper(), 2)")
        self.lock_ok("t", self.ALPHA, extra=("--relock", "--reason", "first fix"))
        self.verify_json("t")
        data = json.loads(self.lock_path("t").read_text(encoding="utf-8"))
        self.assertEqual([h.get("reason") for h in data["history"]], ["first fix"])
        self.assert_iso(data["history"][0].get("at"))
        (self.root / self.RUB).write_bytes(self.RUBRIC.encode() + b"| test_two | x | z |\n")
        self.lock_ok("t", self.ALPHA, extra=("--relock", "--reason", "second"))
        self.verify_json("t")
        data = json.loads(self.lock_path("t").read_text(encoding="utf-8"))
        self.assertEqual([h.get("reason") for h in data["history"]], ["first fix", "second"])
        for h in data["history"]:
            self.assert_iso(h.get("at"))

    def test_relock_without_a_lock_is_usage_error(self):
        before = self.snapshot()
        self.assert_usage_error(self.lock("t", self.ALPHA, extra=("--relock", "--reason", "r")), before)
        self.assertFalse(self.lock_path("t").exists())

    def test_root_defaults_to_current_directory(self):
        r = self.lock("t", self.ALPHA, root=False, cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.lock_path("t").is_file())
        self.assertFalse((self.base / ".brain").exists())
        self.verify_json("t", root=False, cwd=self.root)
        self.edit(self.FILE, "helper(), 1)", "helper(), 2)")
        out = self.verify_json("t", rc=1, root=False, cwd=self.root)
        self.assertEqual(self.triples(out), [("t", self.ALPHA, "changed")])

    # ---- verify ------------------------------------------------------------------

    def test_verify_clean_lock_is_ok(self):
        self.lock_ok("t", self.ALPHA, self.GAMMA)
        self.verify_json("t")
        self.verify_json()

    def test_changed_class_text_is_reported(self):
        self.lock_ok("t", self.ALPHA, self.GAMMA)
        for old, new in [("helper(), 1)", "helper(), 2)"),
                         ("# between the two tests", "# between both tests"),
                         ("def test_two", "def test_2")]:
            with self.subTest(old=old):
                self.edit(self.FILE, old, new)
                self.assertEqual(self.triples(self.verify_json("t", rc=1)), [("t", self.ALPHA, "changed")])
                self.put(self.FILE, self.TEST_SRC)
                self.verify_json("t")

    def test_whitespace_only_changes_count(self):
        self.lock_ok("t")
        for old, new in [("helper(), 1)\n", "helper(), 1)  \n"),
                         ("(helper(), 1)", "(helper(),  1)"),
                         ("1)\n\n    # between", "1)\n\n\n    # between"),
                         ("1)\n\n    # between", "1)\n    # between"),
                         ("\n    # between", "\n        # between")]:
            with self.subTest(old=old, new=new):
                self.edit(self.FILE, old, new)
                self.assertEqual(self.triples(self.verify_json("t", rc=1)), [("t", self.ALPHA, "changed")])
                self.put(self.FILE, self.TEST_SRC)
                self.verify_json("t")

    def test_code_outside_locked_classes_does_not_count(self):
        self.lock_ok("t")
        self.edit(self.FILE, "assertEqual(2, 2)", "assertEqual(3, 3)")
        self.verify_json("t")
        self.edit(self.FILE, "# class Phantom(unittest.TestCase):\n",
                  "# class Phantom(unittest.TestCase):\n\n\nclass AcceptanceNewTests(unittest.TestCase):\n"
                  "    def test_n(self):\n        pass\n")
        self.verify_json("t")
        self.edit(self.FILE, "import unittest\n", "import unittest\n\n\nclass AcceptanceFirstTests("
                  "unittest.TestCase):\n    def test_f(self):\n        pass\n")
        self.verify_json("t")
        self.edit(self.FILE, "    return 1\n", "    return 1  # changed\n")
        self.verify_json("t")
        self.put("tests/test_new.py", self.OTHER_SRC.replace("Gamma", "Delta"))
        self.verify_json("t")
        self.verify_json()

    def test_missing_file_and_missing_class_are_reported(self):
        self.lock_ok("t", self.ALPHA, self.GAMMA)
        (self.root / self.OTHER).unlink()
        self.edit(self.FILE, "class AcceptanceAlphaTests(", "class AcceptanceAlfaTests(")
        out = self.verify_json("t", rc=1)
        self.assertEqual(self.triples(out), sorted([("t", self.ALPHA, "missing-class"),
                                                    ("t", self.GAMMA, "missing-file")]))

    def test_rubric_changed_and_missing_are_reported(self):
        self.lock_ok("t")
        rub = self.root / self.RUB
        original = rub.read_bytes()
        for changed in (original + b"\n", original.replace(b"| y |", b"| z |"), original[:-1]):
            with self.subTest(changed=changed):
                rub.write_bytes(changed)
                out = self.verify_json("t", rc=1)
                self.assertEqual([(p["task"], p["kind"]) for p in out["problems"]], [("t", "rubric-changed")])
                rub.write_bytes(original)
                self.verify_json("t")
        rub.unlink()
        out = self.verify_json("t", rc=1)
        self.assertEqual([(p["task"], p["kind"]) for p in out["problems"]], [("t", "rubric-missing")])

    def test_verify_without_task_checks_every_lock(self):
        self.lock_ok("one", self.ALPHA)
        self.lock_ok("two", self.GAMMA)
        self.verify_json()
        self.edit(self.OTHER, "assertIn(1, [1])", "assertIn(1, [1, 2])")
        self.assertEqual(self.triples(self.verify_json(rc=1)), [("two", self.GAMMA, "changed")])
        self.verify_json("one")

    def test_no_lock_files_is_ok(self):
        self.verify_json()
        (self.root / ".brain/evals/acceptance").mkdir(parents=True)
        self.verify_json()

    def test_unknown_task_is_usage_error(self):
        before = self.snapshot()
        self.assert_usage_error(self.verify("x"), before)
        self.lock_ok("one")
        before = self.snapshot()
        self.assert_usage_error(self.verify("two"), before)
        self.verify_json("one")

    def test_malformed_lock_is_usage_error(self):
        self.lock_ok("good")
        bad = self.root / ".brain/evals/acceptance/bad.json"
        for text in ("{not json", "[]"):
            with self.subTest(text=text):
                bad.write_text(text, encoding="utf-8")
                before = self.snapshot()
                self.assert_usage_error(self.verify("bad"), before)
                self.assert_usage_error(self.verify(), before)
        bad.unlink()
        self.verify_json()

    def test_unreadable_lock_is_usage_error(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root reads any file")
        self.lock_ok("t")
        p = self.lock_path("t")
        os.chmod(p, 0)
        try:
            if os.access(p, os.R_OK):
                self.skipTest("file system ignores the mode")
            for r in (self.verify("t"), self.verify()):
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertTrue(r.stderr.strip())
        finally:
            os.chmod(p, 0o644)

    def test_verify_writes_nothing(self):
        self.lock_ok("t", self.ALPHA, self.GAMMA)
        self.edit(self.FILE, "helper(), 1)", "helper(), 2)")
        (self.root / self.RUB).unlink()
        before = self.snapshot()
        self.verify_json("t", rc=1)
        self.verify_json(rc=1)
        self.verify("nope")
        self.assertEqual(self.snapshot(), before)
        self.put(self.FILE, self.TEST_SRC)
        self.put(self.RUB, self.RUBRIC)
        self.put(".brain/evals/acceptance/bad.json", "{not json")
        before = self.snapshot()
        self.verify("t")
        self.verify()
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
