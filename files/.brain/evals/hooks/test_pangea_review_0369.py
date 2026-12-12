"""Pangea 0.3.69 acceptance tests, R6-R10 of pangea-0369-requirement.md (written before the code).

Every replacement and excused release failure is reviewed in context: the journal line names them (R6),
a review file records them (R7), the next session sees open items (R8), a command closes an item with one
decision and one journal line (R9), the skill text carries the procedure (R10).

Throwaway brains and signed release repos built with the helpers of test_pangea_update (through the module,
so its test classes are not collected twice); R8 reuses ScanBrain of test_upkeep_scan. No network.
Class-shared worlds: each applied update runs the brain's test suite in a worktree, so one update is run per
world in setUpClass and its tests only read it.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_pangea_review_0369.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pangea_update as tpu  # noqa: E402
import test_upkeep_scan as tus  # noqa: E402


class AcceptanceJournalLineTests(tpu.PangeaBase):
    """R6: the journal line of an applied update names the replaced files with their owner copies, the
    excused release failures and the review file. One world: two owner files break the tests (both
    replaced) and the release has a failing test of its own."""
    A_BASE = "".join(f"l{i} = {i}\n" for i in range(1, 11))
    A_OWNER = A_BASE.replace("l1 = 1\n", "l1 = 'OWNERBAD'\n")
    A_KERNEL = A_BASE.replace("l10 = 10\n", "l10 = 100\n")
    RELS = [".claude/skills/s/scripts/a.py", ".claude/skills/s/scripts/b.py"]
    PROBE = ("import unittest\nfrom pathlib import Path\n"
             "ROOT = Path(__file__).resolve().parents[3]\nRELS = RELS_LIST\n"
             "class OwnerProbe(unittest.TestCase):\n    def test_owner_probe(self):\n        for rel in RELS:\n"
             "            self.assertNotIn('OWNERBAD', (ROOT / rel).read_text(encoding='utf-8'), rel)\n")
    PAGE = "journal/2026/11/2026-11-05.md"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.w = cls()
        cls.w.setUp()
        cls.r = cls.w.make()

    @classmethod
    def tearDownClass(cls):
        cls.w.tearDown()
        super().tearDownClass()

    def make(self):
        base = {**self.v1, **{x: self.A_BASE for x in self.RELS}}
        self.release("1.0.0", base)
        self.install()
        page = self.brain / self.PAGE
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("# Day\n\n## Log\n\n- start\n", encoding="utf-8")
        for x in self.RELS:
            (self.brain / x).parent.mkdir(parents=True, exist_ok=True)
            (self.brain / x).write_text(self.A_OWNER, encoding="utf-8")
        self.commit_brain("owner edits")
        new = {**base, **{x: self.A_KERNEL for x in self.RELS},
               ".brain/evals/hooks/test_owner.py": self.PROBE.replace("RELS_LIST", repr(self.RELS)),
               ".brain/evals/hooks/test_rel.py": tpu.FAILING_TEST}
        self.release("1.0.1", new)
        return self.update()

    def line(self):
        lines = [x for x in (self.w.brain / self.PAGE).read_text(encoding="utf-8").splitlines()
                 if x.startswith("- Pangea auto-update")]
        self.assertEqual(len(lines), 1, lines)
        return lines[0]

    def copies(self, rel):
        p = self.w.brain / rel
        return sorted(x.name for x in p.parent.glob(p.name + ".local-*"))

    def test_the_world_is_an_applied_update_with_both_kinds_of_item(self):
        """Fixture guard (existing): both files replaced, one release failure excused. Breaks if R3/R4 regress."""
        self.assertEqual(self.r["result"], "updated", self.r)
        self.assertEqual(self.r["replaced"], self.RELS, self.r)
        self.assertEqual(len(self.r["release_failures"]), 1, self.r)

    def test_line_names_each_replaced_file_with_its_owner_copy(self):
        """Breaks if the line omits the replaced files, names only one of two, or leaves out the owner copy."""
        line = self.line()
        for rel in self.RELS:
            copies = self.copies(rel)
            self.assertEqual(len(copies), 1, copies)
            pat = (r"replaced by the release text \(owner copy kept beside\): (?:[^;]*?, )?\S*"
                   + re.escape(Path(rel).name) + r" \(\S*" + re.escape(copies[0]) + r"\)")
            self.assertRegex(line, pat)

    def test_line_names_each_excused_release_failure(self):
        """Breaks if the line omits the release's own failing tests or names a different string than
        the result's release_failures."""
        line = self.line()
        head = "release tests failing also on a clean install: "
        self.assertIn(head, line)
        for name in self.r["release_failures"]:
            self.assertIn(name, line)
        self.assertNotIn("test_owner_probe", line.split(head)[1])

    def test_line_names_the_review_file_relative_to_the_root(self):
        """Breaks if `to review: <path>` is missing, absolute, or names a file that does not exist."""
        line = self.line()
        m = re.search(r"to review: (\S+?)(?:[;,]|\s|$)", line)
        self.assertIsNotNone(m, line)
        rel = m.group(1)
        self.assertFalse(rel.startswith("/"), rel)
        self.assertTrue((self.w.brain / rel).is_file(), rel)
        self.assertEqual(rel, self.r.get("review"))


class AcceptanceReviewFileTests(tpu.PangeaBase):
    """R7: one JSON review file per applied update that replaced or excused something. Worlds: S (two files
    replaced + one release failure), F (a release failure only), N (the file names already exist), E (the
    review folder cannot be written)."""
    A_BASE = "".join(f"l{i} = {i}\n" for i in range(1, 11))
    A_OWNER = A_BASE.replace("l1 = 1\n", "l1 = 'OWNERBAD'\n")
    A_KERNEL = A_BASE.replace("l10 = 10\n", "l10 = 100\n")
    RELS = [".claude/skills/s/scripts/a.py", ".claude/skills/s/scripts/b.py"]
    PROBE = ("import unittest\nfrom pathlib import Path\n"
             "ROOT = Path(__file__).resolve().parents[3]\nRELS = RELS_LIST\n"
             "class OwnerProbe(unittest.TestCase):\n    def test_owner_probe(self):\n        for rel in RELS:\n"
             "            self.assertNotIn('OWNERBAD', (ROOT / rel).read_text(encoding='utf-8'), rel)\n")
    PAGE = "journal/2026/11/2026-11-05.md"
    DIR = ".brain/runtime.nosync/pangea/review"
    STEM = "1.0.1-20261105-090000"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.worlds = []
        cls.S = cls.world()
        cls.F = cls.world(owner_break=False)
        cls.N = cls.world(hook=cls.sentinels)
        cls.E = cls.world(hook=cls.block_folder)

    @classmethod
    def tearDownClass(cls):
        for w in cls.worlds:
            w.tearDown()
        super().tearDownClass()

    @classmethod
    def world(cls, owner_break=True, hook=None):
        w = cls()
        w.setUp()
        cls.worlds.append(w)
        w.r = w.make(owner_break, hook)
        return w

    @staticmethod
    def sentinels(w):
        d = w.brain / w.DIR
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{w.STEM}.json").write_text("SENTINEL-1\n", encoding="utf-8")
        (d / f"{w.STEM}-2.json").write_text("SENTINEL-2\n", encoding="utf-8")

    @staticmethod
    def block_folder(w):
        d = w.brain / w.DIR
        d.parent.mkdir(parents=True, exist_ok=True)
        d.write_text("not a folder\n", encoding="utf-8")  # the folder cannot be made: writing the file fails

    def make(self, owner_break, hook):
        base = {**self.v1, **{x: self.A_BASE for x in self.RELS}}
        self.release("1.0.0", base)
        self.install()
        page = self.brain / self.PAGE
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("# Day\n\n## Log\n\n- start\n", encoding="utf-8")
        if owner_break:
            for x in self.RELS:
                (self.brain / x).parent.mkdir(parents=True, exist_ok=True)
                (self.brain / x).write_text(self.A_OWNER, encoding="utf-8")
        self.commit_brain("owner edits")
        if hook:
            hook(self)
        new = {**base, **{x: self.A_KERNEL for x in self.RELS},
               ".brain/evals/hooks/test_rel.py": tpu.FAILING_TEST}
        if owner_break:
            new[".brain/evals/hooks/test_owner.py"] = self.PROBE.replace("RELS_LIST", repr(self.RELS))
        self.release("1.0.1", new)
        return self.update()

    def files(self, w):
        d = w.brain / self.DIR
        return sorted(x.name for x in d.iterdir() if x.is_file()) if d.is_dir() else []

    def doc(self, w, name=None):
        p = w.brain / self.DIR / (name or f"{self.STEM}.json")
        self.assertTrue(p.is_file(), f"no review file {p.name}: have {self.files(w)}")
        return json.loads(p.read_text(encoding="utf-8"))

    # world S ------------------------------------------------------------
    def test_one_file_named_from_the_version_and_the_run_time(self):
        """Breaks if no file is written, if two are, or if the name is not <to>-<YYYYMMDD-HHMMSS>.json."""
        self.assertEqual(self.S.r["result"], "updated", self.S.r)
        self.assertEqual(self.files(self.S), [f"{self.STEM}.json"])

    def test_header_carries_version_from_commit_time_and_open_status(self):
        """Breaks if version/from/commit/at/status are missing, wrong, or the file starts closed."""
        d = self.doc(self.S)
        self.assertEqual((d["version"], d["from"], d["status"]), ("1.0.1", "1.0.0", "open"))
        self.assertEqual(d["commit"], self.S.r["commit"])
        self.assertTrue(d["at"].startswith("2026-11-05T09:00"), d["at"])

    def test_one_replaced_item_per_file_in_file_order_with_the_committed_owner_copy(self):
        """Breaks if an item is missing, ids are not r1, r2 in file order, or owner_copy is not the .local- path
        that was committed (holding the owner's text)."""
        d = self.doc(self.S)
        reps = [i for i in d["items"] if i["kind"] == "replaced"]
        self.assertEqual([i["id"] for i in reps], ["r1", "r2"])
        self.assertEqual([i["file"] for i in reps], self.RELS)
        tracked = tpu.git(self.S.brain, "ls-tree", "-r", "--name-only", "HEAD").split("\n")
        for i in reps:
            self.assertRegex(i["owner_copy"], "^" + re.escape(i["file"]) + r"\.local-\d{8}(-\d+)?$")
            self.assertIn(i["owner_copy"], tracked)
            self.assertEqual((self.S.brain / i["owner_copy"]).read_text(encoding="utf-8"), self.A_OWNER)
            self.assertEqual(i["status"], "open")

    def test_replaced_item_tests_are_the_ones_that_made_the_replacement_necessary_sorted(self):
        """Breaks if `tests` is empty, unsorted, or lists the release's own failing test."""
        d = self.doc(self.S)
        reps = [x for x in d["items"] if x["kind"] == "replaced"]
        self.assertTrue(reps)
        for i in reps:
            self.assertIsInstance(i["tests"], list)
            self.assertEqual(i["tests"], sorted(i["tests"]))
            self.assertTrue(any("test_owner_probe" in t for t in i["tests"]), i["tests"])
            self.assertFalse(any("test_bad" in t for t in i["tests"]), i["tests"])

    def test_one_release_failure_item_with_the_results_string(self):
        """Breaks if the excused test has no f1 item, or its string differs from result release_failures."""
        d = self.doc(self.S)
        fails = [i for i in d["items"] if i["kind"] == "release_failure"]
        self.assertEqual([(i["id"], i["test"], i["status"]) for i in fails],
                         [("f1", self.S.r["release_failures"][0], "open")])
        self.assertEqual(len(d["items"]), 3)

    def test_result_last_json_and_log_carry_the_review_path(self):
        """Breaks if `review` is absent from the result, last.json or the last log.jsonl row, or is absolute."""
        rel = f"{self.DIR}/{self.STEM}.json"
        self.assertEqual(self.S.r.get("review"), rel)
        run = self.S.brain / ".brain/runtime.nosync/pangea"
        self.assertEqual(json.loads((run / "last.json").read_text(encoding="utf-8")).get("review"), rel)
        rows = [json.loads(x) for x in (run / "log.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertEqual(rows[-1].get("review"), rel)

    # world F ------------------------------------------------------------
    def test_a_release_failure_alone_still_writes_a_review_file_with_only_that_item(self):
        """Breaks if the file is written only when something was replaced, or invents replaced items."""
        self.assertEqual((self.F.r["result"], self.F.r["replaced"]), ("updated", []), self.F.r)
        d = self.doc(self.F)
        self.assertEqual([(i["id"], i["kind"], i["test"], i["status"]) for i in d["items"]],
                         [("f1", "release_failure", self.F.r["release_failures"][0], "open")])
        self.assertEqual(d["status"], "open")
        self.assertEqual(self.F.r.get("review"), f"{self.DIR}/{self.STEM}.json")

    # world N ------------------------------------------------------------
    def test_an_existing_review_file_is_never_overwritten_the_new_one_gets_the_next_number(self):
        """Breaks if the sentinel files are overwritten, or the new file reuses -2 instead of taking -3."""
        n = self.N.brain / self.DIR
        self.assertEqual((n / f"{self.STEM}.json").read_text(encoding="utf-8"), "SENTINEL-1\n")
        self.assertEqual((n / f"{self.STEM}-2.json").read_text(encoding="utf-8"), "SENTINEL-2\n")
        self.assertEqual(self.files(self.N), [f"{self.STEM}-2.json", f"{self.STEM}-3.json", f"{self.STEM}.json"])
        self.assertEqual(self.N.r.get("review"), f"{self.DIR}/{self.STEM}-3.json")
        self.assertEqual(self.doc(self.N, f"{self.STEM}-3.json")["version"], "1.0.1")

    # world E ------------------------------------------------------------
    def test_an_error_writing_the_review_file_leaves_the_update_applied_and_review_absent(self):
        """Breaks if a review-file error turns the applied update into a failure, or `review` is still set."""
        r = self.E.r
        self.assertEqual(r["result"], "updated", r)
        self.assertNotIn("review", r)
        self.assertEqual(self.E.lock()["version"], "1.0.1")
        self.assertEqual(self.E.text(self.RELS[0]), self.A_KERNEL)

    def test_the_journal_line_still_lists_the_files_when_the_review_file_could_not_be_written(self):
        """Breaks if the journal line depends on the review file existing (omits replaced files / failures)."""
        text = (self.E.brain / self.PAGE).read_text(encoding="utf-8")
        line = [x for x in text.splitlines() if x.startswith("- Pangea auto-update")]
        self.assertEqual(len(line), 1, text)
        for rel in self.RELS:
            self.assertIn(Path(rel).name, line[0])
        self.assertIn("replaced by the release text (owner copy kept beside)", line[0])
        for name in self.E.r["release_failures"]:
            self.assertIn(name, line[0])


class AcceptanceNoReviewFileTests(tpu.PangeaBase):
    """R6/R7 negatives (existing behaviour today, must stay): a clean applied update and a failed update write
    no review file and no review words in the journal line."""
    A_BASE = "".join(f"l{i} = {i}\n" for i in range(1, 11))
    A_KERNEL = A_BASE.replace("l10 = 10\n", "l10 = 100\n")
    REL = ".claude/skills/s/scripts/a.py"
    PAGE = "journal/2026/11/2026-11-05.md"
    DIR = ".brain/runtime.nosync/pangea/review"
    DOC_OWNER = tpu.DOC_V1.replace("line 5\n", "line 5 OWNERBAD\n")
    DOC_KERNEL = tpu.DOC_V1.replace("line 5\n", "line 5 (kernel)\n")
    PROBE = ("import unittest\nfrom pathlib import Path\n"
             "ROOT = Path(__file__).resolve().parents[3]\n"
             "class OwnerProbe(unittest.TestCase):\n    def test_owner_probe(self):\n"
             "        self.assertNotIn('OWNERBAD', (ROOT / 'doc.md').read_text(encoding='utf-8'))\n")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.worlds = []
        cls.C = cls.world(cls.make_clean)
        cls.X = cls.world(cls.make_failed)

    @classmethod
    def tearDownClass(cls):
        for w in cls.worlds:
            w.tearDown()
        super().tearDownClass()

    @classmethod
    def world(cls, make):
        w = cls()
        w.setUp()
        cls.worlds.append(w)
        w.r = make(w)
        return w

    def start(self, files):
        self.release("1.0.0", files)
        self.install()
        page = self.brain / self.PAGE
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("# Day\n\n## Log\n\n- start\n", encoding="utf-8")
        self.commit_brain("page")

    def make_clean(self):
        files = {**self.v1, self.REL: self.A_BASE}
        self.start(files)
        self.release("1.0.1", {**files, self.REL: self.A_KERNEL})
        return self.update()

    def make_failed(self):
        files = {**self.v1, "doc.md": tpu.DOC_V1}
        self.start(files)
        (self.brain / "doc.md").write_text(self.DOC_OWNER, encoding="utf-8")
        self.commit_brain("owner edits doc")
        self.release("1.0.1", {**files, "doc.md": self.DOC_KERNEL, ".brain/evals/hooks/test_owner.py": self.PROBE})
        return self.update()

    def review_files(self, w):
        d = w.brain / self.DIR
        return sorted(x.name for x in d.rglob("*") if x.is_file()) if d.is_dir() else []

    def page(self, w):
        return (w.brain / self.PAGE).read_text(encoding="utf-8")

    def test_a_clean_update_writes_no_review_file_and_no_review_words(self):
        """(existing) Breaks if an update with nothing replaced or excused writes a file, sets `review`, or
        adds replaced/release-failure/to-review text to the line."""
        self.assertEqual(self.C.r["result"], "updated", self.C.r)
        self.assertNotIn("review", self.C.r)
        self.assertEqual(self.review_files(self.C), [])
        page = self.page(self.C)
        for word in ("to review:", "replaced by the release text", "release tests failing"):
            self.assertNotIn(word, page)

    def test_a_clean_update_still_writes_its_journal_line(self):
        """(existing) Breaks if the new journal text replaces the standard line of an update."""
        self.assertIn("- Pangea auto-update: kernel 1.0.0 → 1.0.1", self.page(self.C))

    def test_a_failed_update_writes_no_review_file(self):
        """(existing) Breaks if a failed update (owner markdown breaks the tests) leaves a review file or
        a `review` key."""
        self.assertEqual(self.X.r["result"], "failed", self.X.r)
        self.assertNotIn("review", self.X.r)
        self.assertEqual(self.review_files(self.X), [])
        self.assertNotIn("to review:", self.page(self.X))


class AcceptancePendingReviewScanTests(unittest.TestCase):
    """R8: upkeep_scan lists one `pangea-review` item for open review files, writing nothing."""
    DIR = ".brain/runtime.nosync/pangea/review"

    def setUp(self):
        self.b = tus.ScanBrain()
        self.b.stubs()
        self.addCleanup(self.b.cleanup)
        # Pangea 0.3.70 R5.1: a brain with no defined scope has the `scope` interview due; a defined
        # scope keeps that unrelated item out of these R8 checks.
        (self.b.root / ".brain" / "scope.md").write_text("---\nstatus: approved\n---\n\n# Scope\n",
                                                          encoding="utf-8")

    def put(self, name, items=None, status="open", sub="", raw=None, mtime=None):
        d = self.b.root / self.DIR / sub
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        body = raw if raw is not None else json.dumps(
            {"version": "1.0.1", "from": "1.0.0", "commit": "abc1234", "at": "2026-11-05T09:00:00",
             "status": status, "items": items or []})
        p.write_text(body, encoding="utf-8")
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p.relative_to(self.b.root).as_posix()

    @staticmethod
    def item(i, status="open"):
        return {"id": f"f{i}", "kind": "release_failure", "test": f"test_x{i} (m.C)", "status": status}

    def entry(self):
        due = [d for d in self.b.scan("2026-11-23")["due"] if d["id"] == "pangea-review"]
        self.assertLessEqual(len(due), 1, due)
        return due[0] if due else None

    def snap(self):
        return {p.relative_to(self.b.root).as_posix(): p.read_bytes()
                for p in sorted(self.b.root.rglob("*")) if p.is_file() and ".git" not in p.parts}

    def test_open_files_are_one_item_oldest_first_with_the_open_item_count(self):
        """Breaks if the item is missing, has another shape, lists files newest first, or the count is not
        the number of open items across the files. Files are created newest first on purpose."""
        c = self.put("1.0.3-20261107-090000.json", [self.item(1)], mtime=1_700_000_300)
        a = self.put("1.0.1-20261105-090000.json", [self.item(1), self.item(2)], mtime=1_700_000_100)
        b = self.put("1.0.2-20261106-090000.json", [self.item(1)], mtime=1_700_000_200)
        self.assertEqual(self.entry(), {"id": "pangea-review", "procedure": "daily-journal",
                                        "files": [a, b, c], "count": 4})

    def test_closed_items_of_an_open_file_are_not_counted(self):
        """Breaks if the count includes items whose status is not open."""
        a = self.put("1.0.1-20261105-090000.json",
                     [self.item(1), self.item(2, "keep-release"), self.item(3, "test-fixed"), self.item(4)])
        e = self.entry()
        self.assertIsNotNone(e)
        self.assertEqual((e["files"], e["count"]), ([a], 2))

    def test_files_under_done_are_not_listed(self):
        """Breaks if a closed review file moved to review/done/ is still listed or counted."""
        a = self.put("1.0.2-20261106-090000.json", [self.item(1)])
        self.put("1.0.1-20261105-090000.json", [self.item(1, "kernel-bug")], status="closed", sub="done")
        self.put("1.0.0-20261104-090000.json", [self.item(1)], sub="done")  # even with an open-looking item
        e = self.entry()
        self.assertIsNotNone(e)
        self.assertEqual((e["files"], e["count"]), ([a], 1))

    def test_a_file_that_cannot_be_read_is_still_listed(self):
        """Breaks if an unparseable review file is skipped silently or crashes the scan."""
        bad = self.put("1.0.1-20261105-090000.json", raw="{not json")
        good = self.put("1.0.2-20261106-090000.json", [self.item(1)])
        r = self.b.scan("2026-11-23")
        self.assertTrue(r["ok"], r)
        due = [d for d in r["due"] if d["id"] == "pangea-review"]
        self.assertEqual(len(due), 1, due)
        self.assertEqual(due[0]["files"], [bad, good])
        alone = tus.ScanBrain()
        self.addCleanup(alone.cleanup)
        alone.stubs()
        p = alone.root / self.DIR
        p.mkdir(parents=True)
        (p / "1.0.1-20261105-090000.json").write_text("", encoding="utf-8")
        due = [d for d in alone.scan("2026-11-23")["due"] if d["id"] == "pangea-review"]
        self.assertEqual(len(due), 1, due)

    def test_no_folder_no_open_file_means_no_item(self):
        """(existing) Breaks if the item appears with no review folder, an empty one, or only review/done/ files."""
        self.assertIsNone(self.entry())
        (self.b.root / self.DIR).mkdir(parents=True)
        self.assertIsNone(self.entry())
        self.put("1.0.1-20261105-090000.json", [self.item(1, "keep-release")], status="closed", sub="done")
        self.assertIsNone(self.entry())

    def test_a_review_item_adds_one_entry_and_nothing_else(self):
        """Breaks if the review item duplicates itself or brings other due items along."""
        self.put("1.0.1-20261105-090000.json", [self.item(1)])
        ids = [d["id"] for d in self.b.scan("2026-11-23")["due"]]
        self.assertEqual(ids, ["pangea-review"], ids)

    def test_the_scan_writes_and_moves_nothing(self):
        """Breaks if the scan creates, edits, deletes or moves any file (including review files)."""
        self.put("1.0.1-20261105-090000.json", [self.item(1)])
        self.put("1.0.2-20261106-090000.json", raw="{not json")
        self.put("1.0.0-20261104-090000.json", [self.item(1, "keep-release")], status="closed", sub="done")
        before = self.snap()
        self.assertIsNotNone(self.entry())
        self.assertEqual(self.snap(), before)


class AcceptanceReviewCloseTests(tpu.PangeaBase):
    """R9: `review` and `review-close`. The review file is written by hand from the R7 format, so these tests
    do not depend on R7. The journal pages of yesterday, today and tomorrow exist, so the line lands whatever
    the command's clock and zone."""
    REV = ".brain/runtime.nosync/pangea/review"
    NAME = "1.0.1-20261105-090000.json"
    NOTE = "the test was too specific, restored mine"
    ITEMS = [
        {"id": "r1", "kind": "replaced", "file": ".claude/skills/s/scripts/a.py",
         "owner_copy": ".claude/skills/s/scripts/a.py.local-20261105",
         "tests": ["test_owner_probe (test_owner.OwnerProbe.test_owner_probe)"], "status": "open"},
        {"id": "r2", "kind": "replaced", "file": ".claude/skills/s/scripts/b.py",
         "owner_copy": ".claude/skills/s/scripts/b.py.local-20261105",
         "tests": ["test_owner_probe (test_owner.OwnerProbe.test_owner_probe)"], "status": "open"},
        {"id": "f1", "kind": "release_failure", "test": "test_bad (test_rel.T.test_bad)", "status": "open"},
    ]

    def setUp(self):
        super().setUp()
        self.release("1.0.0", self.v1)
        self.install()
        self.plant()

    def plant(self):
        d = self.brain / self.REV
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        doc = {"version": "1.0.1", "from": "1.0.0", "commit": "abc1234", "at": "2026-11-05T09:00:00",
               "status": "open", "items": json.loads(json.dumps(self.ITEMS))}
        (d / self.NAME).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        self.pages = []
        today = dt.date.today()
        for k in (-1, 0, 1):
            day = today + dt.timedelta(days=k)
            p = self.brain / "journal" / f"{day:%Y}" / f"{day:%m}" / f"{day.isoformat()}.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# Day\n\n## Log\n\n- start\n", encoding="utf-8")
            self.pages.append(p)

    @property
    def rel(self):
        return f"{self.REV}/{self.NAME}"

    def cli(self, *args):
        return subprocess.run([sys.executable, str(tpu.SCRIPT), *args, "--root", str(self.brain)],
                              cwd=str(self.brain), capture_output=True, text=True, timeout=120, env=tpu.GIT_ENV)

    def close(self, item, outcome="keep-release", note=None, rel=None):
        return self.cli("review-close", rel or self.rel, "--item", item, "--outcome", outcome,
                        "--note", self.NOTE if note is None else note)

    def ok(self, p):
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def load(self, done=False):
        p = self.brain / self.REV / ("done" if done else "") / self.NAME
        self.assertTrue(p.is_file(), f"review file not at {p.relative_to(self.brain)}")
        return json.loads(p.read_text(encoding="utf-8"))

    @staticmethod
    def by_id(doc):
        return {i["id"]: i for i in doc["items"]}

    def review_lines(self):
        return [x for p in self.pages for x in p.read_text(encoding="utf-8").splitlines()
                if x.startswith("- Pangea review")]

    def snap(self):
        return {p.relative_to(self.brain).as_posix(): p.read_bytes()
                for p in sorted(self.brain.rglob("*"))
                if p.is_file() and ".git" not in p.parts and "locks" not in p.parts}

    # review -------------------------------------------------------------
    def test_review_prints_the_open_files_and_items_as_json_and_exits_0(self):
        """Breaks if `review` does not exist, exits non-zero, prints non-JSON, or leaves out the file or an item."""
        p = self.cli("review")
        self.ok(p)
        json.loads(p.stdout)
        for needle in (self.NAME, "r1", "r2", "f1"):
            self.assertIn(needle, p.stdout)

    def test_review_with_no_review_folder_exits_0(self):
        """Breaks if `review` fails on a brain that has no review folder."""
        shutil.rmtree(self.brain / self.REV)
        p = self.cli("review")
        self.ok(p)
        json.loads(p.stdout)

    def test_review_no_longer_names_a_file_once_all_its_items_are_closed(self):
        """Breaks if a closed file (moved to done/) is still printed as open."""
        for i in ("r1", "r2", "f1"):
            self.ok(self.close(i, "test-fixed" if i == "f1" else "keep-release"))
        p = self.cli("review")
        self.ok(p)
        self.assertNotIn(self.NAME, p.stdout)

    # one decision on one item -------------------------------------------
    def test_closing_one_item_sets_status_note_and_time_and_leaves_the_others_untouched(self):
        """Breaks if the close loses or rewrites another item, leaves status open, drops the note or closed_at,
        or closes/moves the file while items are still open."""
        self.ok(self.close("r2", "port-intent"))
        doc = self.load()
        items = self.by_id(doc)
        self.assertEqual((items["r2"]["status"], items["r2"]["note"]), ("port-intent", self.NOTE))
        self.assertTrue(isinstance(items["r2"].get("closed_at"), str) and items["r2"]["closed_at"])
        self.assertEqual(items["r1"], self.ITEMS[0])
        self.assertEqual(items["f1"], self.ITEMS[2])
        self.assertEqual([i["id"] for i in doc["items"]], ["r1", "r2", "f1"])
        self.assertEqual(doc["status"], "open")
        self.assertFalse((self.brain / self.REV / "done" / self.NAME).exists())

    def test_every_listed_outcome_is_recorded_as_the_item_status(self):
        """Breaks if an outcome of the list is refused or stored under another status."""
        cases = [("r1", o) for o in ("restore-owner", "keep-release", "port-intent", "kernel-bug")]
        cases += [("f1", "test-fixed"), ("f1", "kernel-bug")]
        for item, outcome in cases:
            with self.subTest(item=item, outcome=outcome):
                self.plant()
                self.ok(self.close(item, outcome))
                self.assertEqual(self.by_id(self.load())[item]["status"], outcome)

    def test_the_close_writes_one_journal_line_in_the_given_format_for_a_replaced_item(self):
        """Breaks if the Log line is missing, doubled, or differs from
        `- Pangea review <version> <file>: <outcome>, <note> (observed).`"""
        self.ok(self.close("r1", "restore-owner"))
        self.assertEqual(self.review_lines(),
                         [f"- Pangea review 1.0.1 {self.ITEMS[0]['file']}: restore-owner, {self.NOTE} (observed)."])

    def test_the_close_names_the_test_in_the_journal_line_for_a_release_failure_item(self):
        """Breaks if a release_failure item's line names a file (it has none) instead of the test."""
        self.ok(self.close("f1", "test-fixed"))
        self.assertEqual(self.review_lines(),
                         [f"- Pangea review 1.0.1 {self.ITEMS[2]['test']}: test-fixed, {self.NOTE} (observed)."])

    def test_the_journal_line_goes_inside_the_log_section_of_one_page(self):
        """Breaks if the line is appended outside `## Log` or written to several pages."""
        self.ok(self.close("r1"))
        hits = [p for p in self.pages if "- Pangea review" in p.read_text(encoding="utf-8")]
        self.assertEqual(len(hits), 1, hits)
        text = hits[0].read_text(encoding="utf-8")
        self.assertGreater(text.index("- Pangea review"), text.index("## Log"))

    def test_with_no_journal_page_the_close_still_succeeds(self):
        """Breaks if a missing journal page makes the close fail or skip the item update (best effort line)."""
        for p in self.pages:
            p.unlink()
        self.ok(self.close("r1"))
        self.assertEqual(self.by_id(self.load())["r1"]["status"], "keep-release")

    # the file moves when nothing is open ---------------------------------
    def test_the_last_close_marks_the_file_closed_and_moves_it_to_done_with_every_item_intact(self):
        """Breaks if the file stays at the top with nothing open, is not marked closed, is not moved, or a close
        (in any order) loses or rewrites an earlier decision."""
        self.ok(self.close("f1", "kernel-bug", note="release is wrong"))
        self.assertTrue((self.brain / self.REV / self.NAME).is_file())
        self.ok(self.close("r2", "keep-release", note="my code was wrong"))
        self.assertTrue((self.brain / self.REV / self.NAME).is_file())
        self.ok(self.close("r1", "restore-owner", note="test too specific"))
        self.assertFalse((self.brain / self.REV / self.NAME).exists())
        doc = self.load(done=True)
        self.assertEqual(doc["status"], "closed")
        items = self.by_id(doc)
        self.assertEqual([(items[i]["status"], items[i]["note"]) for i in ("f1", "r2", "r1")],
                         [("kernel-bug", "release is wrong"), ("keep-release", "my code was wrong"),
                          ("restore-owner", "test too specific")])
        self.assertEqual(len(self.review_lines()), 3)

    # nothing else is written ---------------------------------------------
    def test_the_command_edits_only_the_review_file_and_the_journal_page(self):
        """Breaks if the close edits, creates or deletes any other brain file (the owner copies, the code, the
        lock, last.json, state)."""
        self.ok(self.cli("review"))
        before = self.snap()
        self.ok(self.close("r1", "restore-owner"))
        self.ok(self.close("r2", "keep-release"))
        self.ok(self.close("f1", "test-fixed"))
        after = self.snap()
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        allowed = {p.relative_to(self.brain).as_posix() for p in self.pages}
        stray = {k for k in changed if k not in allowed and not k.startswith(self.REV + "/")}
        self.assertEqual(stray, set())
        self.assertTrue(changed)  # the close did something (a no-op command must not pass)

    # refusals ------------------------------------------------------------
    def test_refused_closes_exit_2_and_write_nothing(self):
        """Breaks if an unknown file (a path outside the review folder, by relative, `..` or absolute path
        included), an unknown item, an outcome outside the list or an empty note is accepted, exits other than 2,
        or writes anything (review file, done/, journal)."""
        lock = ".brain/kernel-lock.json"
        cases = {
            "unknown file": dict(rel=f"{self.REV}/9.9.9-20260101-000000.json"),
            "doc outside the folder": dict(rel="doc.md"),
            "lock file outside the folder": dict(rel=lock),
            "dotdot out of the folder": dict(rel=f"{self.REV}/../../../kernel-lock.json"),
            "absolute path outside": dict(rel=str(self.brain / lock)),
            "unknown item": dict(item="r9"),
            "outcome not in the list": dict(outcome="done"),
            "empty outcome": dict(outcome=""),
            "empty note": dict(empty=True),
        }
        before = self.snap()
        for label, kw in cases.items():
            with self.subTest(label):
                p = self.cli("review-close", kw.get("rel", self.rel), "--item", kw.get("item", "r1"),
                             "--outcome", kw.get("outcome", "keep-release"),
                             "--note", "" if kw.get("empty") else self.NOTE)
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                self.assertEqual(self.snap(), before)
        self.ok(self.close("r1"))  # the command exists and the state was left usable

    def test_closing_an_item_twice_is_refused_and_keeps_the_first_decision(self):
        """Breaks if an already closed item can be closed again (overwriting outcome, note or the journal)."""
        self.ok(self.close("r1", "keep-release", note="first"))
        before = self.snap()
        p = self.close("r1", "kernel-bug", note="second")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual(self.snap(), before)
        item = self.by_id(self.load())["r1"]
        self.assertEqual((item["status"], item["note"]), ("keep-release", "first"))


class AcceptanceReviewProcedureTextTests(unittest.TestCase):
    """R10: daily-journal SKILL.md § Upkeep carries the pangea-review procedure (text check)."""

    @staticmethod
    def upkeep():
        text = (tpu.ROOT / ".claude/skills/daily-journal/SKILL.md").read_text(encoding="utf-8")
        m = re.search(r"^## Upkeep[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
        assert m, "no ## Upkeep section"
        return m.group(1)

    def test_upkeep_has_the_pangea_review_entry(self):
        """Breaks if § Upkeep lacks a `pangea-review` entry (the procedure for the item of R8)."""
        self.assertIn("`pangea-review`", self.upkeep())

    def test_the_four_outcomes_are_named_in_the_section(self):
        """Breaks if any of restore-owner, keep-release, port-intent, kernel-bug is missing from § Upkeep."""
        sec = self.upkeep()
        for outcome in ("restore-owner", "keep-release", "port-intent", "kernel-bug"):
            self.assertIn(outcome, sec)

    def test_the_close_command_is_named(self):
        """Breaks if the section does not tell the session how to close an item (`review-close`)."""
        self.assertIn("pangea_update.py review-close", self.upkeep())

    def test_the_session_reads_owner_copy_and_release_text_before_acting(self):
        """Breaks if the text drops the owner copy or `git show <commit>` (the in-context analysis step)."""
        sec = self.upkeep()
        self.assertIn("owner_copy", sec)
        self.assertIn("git show", sec)

    def test_a_kernel_bug_goes_to_the_shared_diary_as_a_problem_entry(self):
        """Breaks if the shared-diary `problem` entry for a kernel bug is not described."""
        sec = self.upkeep()
        self.assertIn("kernel-bug", sec)
        tail = sec[sec.index("kernel-bug"):]
        self.assertIn("problem", tail)
        self.assertIn("diary", tail)


if __name__ == "__main__":
    unittest.main()
