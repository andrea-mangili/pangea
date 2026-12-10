"""Mutation-driven tests for Pangea 0.3.69 review code (R6-R9), fast and in-process.

They complement the locked acceptance file test_pangea_review_0369.py: direct calls to write_review, record,
open_reviews, close_review, review_order, main and upkeep_scan.pangea_review, expected values derived from
pangea-0369-requirement.md. No network, no release repos.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_pangea_review_0369_mutants.py
"""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / ".claude/skills/daily-journal/scripts"
REV = ".brain/runtime.nosync/pangea/review"
RUNTIME = ".brain/runtime.nosync/pangea"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pu = load("pangea_update_mutants_under_test", SCRIPTS / "pangea_update.py")
sys.path.insert(0, str(SCRIPTS))
us = load("upkeep_scan_mutants_under_test", SCRIPTS / "upkeep_scan.py")

NOW = dt.datetime(2026, 11, 5, 9, 0, 0, 123456)
STEM = "1.0.1-20261105-090000"


def res(**kw):
    r = {"result": "updated", "from": "1.0.0", "to": "1.0.1", "commit": "abc1234", "added": [], "updated": [],
         "merged": [], "removed": [], "conflicts": [], "kept": [], "rejected": [], "replaced": [],
         "release_failures": []}
    r.update(kw)
    return r


class Brain(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = Path(self._t.name).resolve()
        (self.root / RUNTIME).mkdir(parents=True)
        (self.root / ".brain/config.md").write_text(
            '# Config\n\n```json brain-config\n{"timezone": "UTC"}\n```\n', encoding="utf-8")
        self.rdir = self.root / REV

    def put(self, name, doc, sub=""):
        d = self.rdir / sub
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
        return f"{REV}/{sub + '/' if sub else ''}{name}"

    def page(self, day=NOW.date()):
        p = self.root / "journal" / f"{day:%Y}" / f"{day:%m}" / f"{day.isoformat()}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# Day\n\n## Log\n\n- start\n", encoding="utf-8")
        return p


class WriteReviewTests(Brain):
    def test_document_shape_and_content(self):
        r = res(replaced=["a.py", "b.py"], owner_copies={"a.py": "a.py.local-20261105", "b.py": "b.py.local-20261105"},
                replace_tests=["t_z (m.Z)", "t_a (m.A)"], release_failures=["t_y (m.Y)", "t_b (m.B)"])
        rel = pu.write_review(self.root, NOW, r)
        self.assertEqual(rel, f"{REV}/{STEM}.json")
        doc = json.loads((self.root / rel).read_text(encoding="utf-8"))
        self.assertEqual(doc, {
            "version": "1.0.1", "from": "1.0.0", "commit": "abc1234", "at": "2026-11-05T09:00:00", "status": "open",
            "items": [
                {"id": "r1", "kind": "replaced", "file": "a.py", "owner_copy": "a.py.local-20261105",
                 "tests": ["t_a (m.A)", "t_z (m.Z)"], "status": "open"},
                {"id": "r2", "kind": "replaced", "file": "b.py", "owner_copy": "b.py.local-20261105",
                 "tests": ["t_a (m.A)", "t_z (m.Z)"], "status": "open"},
                {"id": "f1", "kind": "release_failure", "test": "t_b (m.B)", "status": "open"},
                {"id": "f2", "kind": "release_failure", "test": "t_y (m.Y)", "status": "open"}]})
        self.assertTrue((self.root / rel).read_text(encoding="utf-8").endswith("\n"))

    def test_creates_the_runtime_folders_when_missing(self):
        import shutil
        shutil.rmtree(self.root / RUNTIME)
        rel = pu.write_review(self.root, NOW, res(release_failures=["t (m.T)"]))
        self.assertTrue((self.root / rel).is_file())

    def test_release_failure_only_has_no_replaced_items(self):
        rel = pu.write_review(self.root, NOW, res(release_failures=["t (m.T)"]))
        doc = json.loads((self.root / rel).read_text(encoding="utf-8"))
        self.assertEqual([i["id"] for i in doc["items"]], ["f1"])

    def test_replaced_only_has_no_failure_items(self):
        rel = pu.write_review(self.root, NOW, res(replaced=["a.py"], owner_copies={"a.py": "a.py.local-1"}))
        doc = json.loads((self.root / rel).read_text(encoding="utf-8"))
        self.assertEqual([(i["id"], i["owner_copy"], i["tests"]) for i in doc["items"]], [("r1", "a.py.local-1", [])])

    def test_missing_owner_copy_is_null_not_another_files_copy(self):
        rel = pu.write_review(self.root, NOW, res(replaced=["a.py", "b.py"], owner_copies={"b.py": "b.py.local-1"}))
        doc = json.loads((self.root / rel).read_text(encoding="utf-8"))
        self.assertEqual([i["owner_copy"] for i in doc["items"]], [None, "b.py.local-1"])

    def test_nothing_to_review_writes_nothing(self):
        cases = [res(), res(result="failed", replaced=["a.py"], release_failures=["t (m.T)"]),
                 res(result="deferred", replaced=["a.py"]), res(result="off", release_failures=["t (m.T)"])]
        for r in cases:
            with self.subTest(result=r["result"], replaced=r["replaced"]):
                self.assertIsNone(pu.write_review(self.root, NOW, r))
                self.assertFalse(self.rdir.exists())

    def test_same_second_never_overwrites_and_numbers_from_two(self):
        r = res(release_failures=["t (m.T)"])
        names = [pu.write_review(self.root, NOW, r) for _ in range(3)]
        self.assertEqual(names, [f"{REV}/{STEM}.json", f"{REV}/{STEM}-2.json", f"{REV}/{STEM}-3.json"])
        first = (self.root / names[0]).read_text(encoding="utf-8")
        pu.write_review(self.root, NOW, res(release_failures=["other (m.O)"]))
        self.assertEqual((self.root / names[0]).read_text(encoding="utf-8"), first)

    def test_existing_foreign_file_is_kept(self):
        self.put(f"{STEM}.json", "SENTINEL")
        rel = pu.write_review(self.root, NOW, res(release_failures=["t (m.T)"]))
        self.assertEqual(rel, f"{REV}/{STEM}-2.json")
        self.assertEqual((self.rdir / f"{STEM}.json").read_text(encoding="utf-8"), "SENTINEL")

    def test_no_temp_file_is_left_behind(self):
        pu.write_review(self.root, NOW, res(release_failures=["t (m.T)"]))
        pu.write_review(self.root, NOW, res(release_failures=["t (m.T)"]))
        self.assertEqual(sorted(p.name for p in self.rdir.iterdir()), [f"{STEM}-2.json", f"{STEM}.json"])

    def test_temp_helper_cleans_up_and_reraises_when_the_write_fails(self):
        self.rdir.mkdir(parents=True)
        with self.assertRaises(TypeError):
            pu._temp_with(self.rdir, 5)
        self.assertEqual(list(self.rdir.iterdir()), [])

    def test_temp_helper_writes_text_to_a_non_json_name(self):
        self.rdir.mkdir(parents=True)
        p = pu._temp_with(self.rdir, "hello\n")
        self.assertEqual(p.read_text(encoding="utf-8"), "hello\n")
        self.assertNotEqual(p.suffix, ".json")
        self.assertEqual(list(self.rdir.glob("*.json")), [])


class ReviewOrderTests(unittest.TestCase):
    def test_pangea_update_order_key(self):
        self.assertEqual(pu.review_order(Path("1.0.1-20261105-090000.json")), ("20261105-090000", 1, "1.0.1-20261105-090000.json"))
        self.assertEqual(pu.review_order(Path("x/1.0.1-20261105-090000-12.json"))[:2], ("20261105-090000", 12))

    def test_scan_order_key(self):
        self.assertEqual(us.review_order(Path("1.0.1-20261105-090000.json")), ("20261105-090000", 1, "1.0.1-20261105-090000.json"))
        self.assertEqual(us.review_order(Path("x/1.0.1-20261105-090000-12.json"))[:2], ("20261105-090000", 12))

    def test_order_is_by_stamp_then_number_not_by_name(self):
        names = ["0.3.99-20261105-080000.json", "0.3.100-20261105-090000.json", "0.3.100-20261105-090000-2.json",
                 "0.3.100-20261105-090000-10.json", "0.3.100-20261106-000000.json"]
        scrambled = [Path(n) for n in reversed(names)]
        for fn in (pu.review_order, us.review_order):
            self.assertEqual([p.name for p in sorted(scrambled, key=fn)], names)


class RecordTests(Brain):
    def line(self, page):
        out = [x for x in page.read_text(encoding="utf-8").splitlines() if x.startswith("- Pangea auto-update")]
        self.assertEqual(len(out), 1, out)
        return out[0]

    def test_line_lists_replaced_failures_and_review_exactly(self):
        page = self.page()
        r = res(added=["n1", "n2"], replaced=["a.py", "b.py"], owner_copies={"a.py": "a.py.local-20261105"},
                release_failures=["t1 (m.T)", "t2 (m.T)"])
        pu.record(self.root, {}, NOW.date(), NOW, r)
        rel = f"{REV}/{STEM}.json"
        self.assertEqual(self.line(page),
                         "- Pangea auto-update: kernel 1.0.0 → 1.0.1, 2 files; "
                         "replaced by the release text (owner copy kept beside): a.py (a.py.local-20261105), b.py; "
                         "release tests failing also on a clean install: t1 (m.T), t2 (m.T); "
                         f"to review: {rel}; commit `abc1234`, undo with `git revert abc1234` (observed).")
        self.assertEqual(r["review"], rel)
        last = json.loads((self.root / RUNTIME / "last.json").read_text(encoding="utf-8"))
        self.assertEqual(last["review"], rel)
        row = json.loads((self.root / RUNTIME / "log.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["review"], rel)

    def test_failures_only_line(self):
        page = self.page()
        pu.record(self.root, {}, NOW.date(), NOW, res(release_failures=["t1 (m.T)"]))
        self.assertEqual(self.line(page),
                         "- Pangea auto-update: kernel 1.0.0 → 1.0.1, 0 files; "
                         "release tests failing also on a clean install: t1 (m.T); "
                         f"to review: {REV}/{STEM}.json; commit `abc1234`, undo with `git revert abc1234` (observed).")

    def test_clean_update_line_has_no_review_words(self):
        page = self.page()
        r = res(added=["x"])
        pu.record(self.root, {}, NOW.date(), NOW, r)
        self.assertEqual(self.line(page), "- Pangea auto-update: kernel 1.0.0 → 1.0.1, 1 files; "
                                          "commit `abc1234`, undo with `git revert abc1234` (observed).")
        self.assertNotIn("review", r)
        self.assertFalse(self.rdir.exists())

    def test_reprofile_record_writes_no_review_file(self):
        self.page()
        r = res(replaced=["a.py"], release_failures=["t (m.T)"])  # result "updated" shape, but last=False
        pu.record(self.root, {}, NOW.date(), NOW, r, last=False)
        self.assertFalse(self.rdir.exists())
        self.assertNotIn("review", r)

    def test_a_review_write_error_keeps_the_record_and_the_files_in_the_line(self):
        page = self.page()
        (self.root / RUNTIME / "review").write_text("not a folder\n", encoding="utf-8")
        r = res(replaced=["a.py"], owner_copies={"a.py": "a.py.local-1"}, release_failures=["t (m.T)"])
        pu.record(self.root, {}, NOW.date(), NOW, r)
        self.assertNotIn("review", r)
        line = self.line(page)
        self.assertIn("a.py (a.py.local-1)", line)
        self.assertIn("t (m.T)", line)
        self.assertNotIn("to review", line)
        self.assertTrue((self.root / RUNTIME / "last.json").is_file())
        self.assertNotIn("review", json.loads((self.root / RUNTIME / "last.json").read_text(encoding="utf-8")))


class OpenReviewsTests(Brain):
    def doc(self, *statuses, version="1.0.1"):
        return {"version": version, "commit": "abc", "status": "open",
                "items": [{"id": f"f{i}", "status": s} for i, s in enumerate(statuses, 1)]}

    def test_open_files_oldest_first_with_only_their_open_items(self):
        c = self.put("1.0.3-20261107-090000.json", self.doc("open"))
        a = self.put("0.9.9-20261105-090000-2.json", self.doc("open", "keep-release", "open", version="0.9.9"))
        b = self.put("1.0.2-20261106-090000.json", self.doc("open"))
        a1 = self.put("0.9.9-20261105-090000.json", self.doc("open", version="0.9.9"))
        out = pu.open_reviews(self.root)
        self.assertEqual([f["file"] for f in out["open"]], [a1, a, b, c])
        second = out["open"][1]
        self.assertEqual((second["version"], second["commit"]), ("0.9.9", "abc"))
        self.assertEqual([i["id"] for i in second["items"]], ["f1", "f3"])
        self.assertEqual(out["unreadable"], [])

    def test_closed_file_done_folder_and_no_folder(self):
        self.assertEqual(pu.open_reviews(self.root), {"open": [], "unreadable": []})
        self.put("1.0.1-20261105-090000.json", self.doc("keep-release", "kernel-bug"))
        self.put("1.0.0-20261104-090000.json", self.doc("open"), sub="done")
        self.assertEqual(pu.open_reviews(self.root), {"open": [], "unreadable": []})

    def test_unreadable_files_are_reported_separately_in_order(self):
        bad = [self.put("1.0.1-20261105-090000.json", "{not json"),
               self.put("1.0.2-20261106-090000.json", json.dumps({"no": "items"})),
               self.put("1.0.3-20261107-090000.json", json.dumps([1, 2])),
               self.put("1.0.4-20261108-090000.json", json.dumps({"items": 5})),
               self.put("1.0.5-20261109-090000.json", json.dumps({"items": ["x"]}))]
        good = self.put("1.0.6-20261110-090000.json", self.doc("open"))
        out = pu.open_reviews(self.root)
        self.assertEqual(out["unreadable"], bad)
        self.assertEqual([f["file"] for f in out["open"]], [good])

    def test_missing_version_and_commit_are_null(self):
        self.put("1.0.1-20261105-090000.json", {"items": [{"id": "f1", "status": "open"}]})
        f = pu.open_reviews(self.root)["open"][0]
        self.assertEqual((f["version"], f["commit"]), (None, None))


class MainReviewTests(Brain):
    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pu.main([*args, "--root", str(self.root)])
        return code, out.getvalue()

    def test_review_prints_open_reviews_and_returns_0(self):
        self.put("1.0.1-20261105-090000.json", {"version": "1.0.1", "items": [{"id": "f1", "status": "open"}]})
        code, out = self.run_main("review")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), json.loads(json.dumps(pu.open_reviews(self.root))))
        self.assertEqual(json.loads(out)["open"][0]["items"], [{"id": "f1", "status": "open"}])

    def test_review_close_prints_the_result_and_returns_0(self):
        self.put("1.0.1-20261105-090000.json", {"version": "1.0.1", "items": [{"id": "f1", "status": "open", "test": "t"}]})
        self.page(dt.date.today())
        code, out = self.run_main("review-close", f"{REV}/1.0.1-20261105-090000.json", "--item", "f1",
                                  "--outcome", "test-fixed", "--note", "fixed it")
        self.assertEqual(code, 0)
        r = json.loads(out)
        self.assertEqual((r["ok"], r["item"], r["status"], r["closed"]), (True, "f1", "test-fixed", True))
        self.assertEqual(r["file"], f"{REV}/done/1.0.1-20261105-090000.json")

    def test_review_close_requires_item_outcome_and_note(self):
        full = ["review-close", f"{REV}/x.json", "--item", "r1", "--outcome", "keep-release", "--note", "n"]
        for flag in ("--item", "--outcome", "--note"):
            args = list(full)
            i = args.index(flag)
            del args[i:i + 2]
            with self.subTest(missing=flag):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    pu.main([*args, "--root", str(self.root)])
                self.assertEqual(cm.exception.code, 2)

    def test_review_close_refused_prints_error_and_returns_2(self):
        code, out = self.run_main("review-close", f"{REV}/nope.json", "--item", "f1", "--outcome", "keep-release",
                                  "--note", "x")
        self.assertEqual(code, 2)
        r = json.loads(out)
        self.assertIs(r["ok"], False)
        self.assertIn("not an open review file", r["error"])


class CloseReviewTests(Brain):
    NAME = "1.0.1-20261105-090000.json"

    def setUp(self):
        super().setUp()
        self.items = [{"id": "r1", "kind": "replaced", "file": "a.py", "status": "open"},
                      {"id": "f1", "kind": "release_failure", "test": "t (m.T)", "status": "open"},
                      {"id": "x1", "kind": "other", "status": "open"}]
        self.rel = self.put(self.NAME, {"version": "1.0.1", "status": "open", "items": self.items})
        self.p = self.root / self.rel
        self.pg = self.page()

    def close(self, item="r1", outcome="keep-release", note="why", file=None, now=NOW):
        return pu.close_review(self.root, {}, file or self.rel, item, outcome, note, now)

    def refused(self, *a, **kw):
        before = {q: q.read_bytes() for q in self.root.rglob("*") if q.is_file()}
        with self.assertRaises(pu.Refused):
            self.close(*a, **kw)
        after = {q: q.read_bytes() for q in self.root.rglob("*") if q.is_file()}
        self.assertEqual(after, before)

    def logged(self):
        return [x for x in self.pg.read_text(encoding="utf-8").splitlines() if x.startswith("- Pangea review")]

    def test_result_and_item_fields(self):
        out = self.close("r1", "port-intent", "  two\n words  ")
        self.assertEqual(out, {"ok": True, "file": self.rel, "item": "r1", "status": "port-intent", "closed": False})
        doc = json.loads(self.p.read_text(encoding="utf-8"))
        it = doc["items"][0]
        self.assertEqual((it["status"], it["note"], it["closed_at"]), ("port-intent", "two words", "2026-11-05T09:00:00"))
        self.assertEqual(doc["status"], "open")
        self.assertEqual(doc["items"][1:], self.items[1:])
        self.assertEqual(self.logged(), ["- Pangea review 1.0.1 a.py: port-intent, two words (observed)."])

    def test_absolute_path_is_accepted(self):
        out = self.close(file=str(self.p))
        self.assertTrue(out["ok"])

    def test_journal_names_file_then_test_then_item_id(self):
        self.close("f1", "test-fixed", "n1")
        self.close("x1", "kernel-bug", "n2")
        self.assertEqual(self.logged(), ["- Pangea review 1.0.1 t (m.T): test-fixed, n1 (observed).",
                                         "- Pangea review 1.0.1 x1: kernel-bug, n2 (observed)."])

    def test_last_close_moves_the_file_and_marks_it_closed(self):
        self.close("r1")
        self.close("f1")
        self.assertTrue(self.p.is_file())
        out = self.close("x1")
        self.assertEqual((out["closed"], out["file"]), (True, f"{REV}/done/{self.NAME}"))
        self.assertFalse(self.p.exists())
        doc = json.loads((self.rdir / "done" / self.NAME).read_text(encoding="utf-8"))
        self.assertEqual((doc["status"], [i["status"] for i in doc["items"]]), ("closed", ["keep-release"] * 3))

    def test_done_name_collision_gets_a_number_and_keeps_the_old_file(self):
        self.put(self.NAME, "OLD-1", sub="done")
        self.put("1.0.1-20261105-090000-2.json", "OLD-2", sub="done")
        for i in ("r1", "f1"):
            self.close(i)
        out = self.close("x1")
        self.assertEqual(out["file"], f"{REV}/done/1.0.1-20261105-090000-3.json")
        self.assertEqual((self.rdir / "done" / self.NAME).read_text(encoding="utf-8"), "OLD-1")
        self.assertEqual((self.rdir / "done" / "1.0.1-20261105-090000-2.json").read_text(encoding="utf-8"), "OLD-2")

    def test_single_collision_takes_two(self):
        self.put(self.NAME, "OLD-1", sub="done")
        for i in ("r1", "f1", "x1"):
            out = self.close(i)
        self.assertEqual(out["file"], f"{REV}/done/1.0.1-20261105-090000-2.json")

    def test_refusals_write_nothing(self):
        self.refused(file=f"{REV}/missing.json")
        self.refused(file=REV)  # a folder
        self.refused(item="zzz")
        self.refused(outcome="finished")
        self.refused(outcome="")
        self.refused(note="")
        self.refused(note=" \n\t ")
        good = {"version": "1", "items": [{"id": "r1", "file": "a.py", "status": "open"}]}
        self.put("notes.txt", good)  # valid content, wrong suffix
        self.refused(file=f"{REV}/notes.txt")
        self.put("x.json", good, sub="done")
        self.refused(file=f"{REV}/done/x.json")  # inside the folder tree, not at its top
        (self.root / "other.json").write_text(json.dumps(good), encoding="utf-8")
        self.refused(file="other.json")
        (self.rdir / "dir.json").mkdir()  # right parent and suffix, not a file
        self.refused(file=f"{REV}/dir.json")

    def test_every_outcome_of_the_list_is_accepted_and_nothing_else(self):
        self.assertEqual(pu.OUTCOMES, ("restore-owner", "keep-release", "port-intent", "kernel-bug", "test-fixed"))

    def test_unreadable_review_file_is_refused(self):
        for body in ("{bad", "[1]", json.dumps({"no": 1}), json.dumps({"items": 3})):
            with self.subTest(body=body):
                self.p.write_text(body, encoding="utf-8")
                self.refused()

    def test_closed_item_is_refused_and_keeps_its_first_decision(self):
        self.close("r1", "keep-release", "first")
        self.refused("r1", "kernel-bug", "second")
        self.assertEqual(json.loads(self.p.read_text(encoding="utf-8"))["items"][0]["note"], "first")

    def test_an_item_without_a_status_is_not_open(self):
        self.p.write_text(json.dumps({"items": [{"id": "z"}]}), encoding="utf-8")
        self.refused("z")

    def test_a_held_lock_refuses_and_is_not_released_by_us(self):
        base = pu.lock.locks_dir(self.root)
        pu.lock.acquire(base, "pangea-review", owner="someone-else", ttl_min=30, pid_bound=True)
        self.refused()
        self.refused()  # still held by the other owner: our failed attempt did not release it

    def test_the_lock_is_released_after_a_close_and_after_a_refusal(self):
        base = pu.lock.locks_dir(self.root)
        self.close("r1")
        self.refused(item="zzz")
        pu.lock.acquire(base, "pangea-review", owner="probe", ttl_min=30, pid_bound=True)  # raises if still held
        pu.lock.release(base, "pangea-review", "probe")

    def test_the_lock_is_pid_bound_while_the_close_runs(self):
        seen = []
        real = pu._close_locked

        def spy(*a, **kw):
            seen.append(json.loads((pu.lock.locks_dir(self.root) / "pangea-review.lock" / "owner.json")
                                   .read_text(encoding="utf-8")))
            return real(*a, **kw)

        pu._close_locked = spy
        try:
            self.close("r1")
        finally:
            pu._close_locked = real
        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0]["pid_bound"], True)
        self.assertEqual(seen[0]["owner"], f"pangea-review-{os.getpid()}")

    def test_default_clock_is_used_when_none_given(self):
        today = dt.date.today()
        pg = self.page(today)
        out = pu.close_review(self.root, {}, self.rel, "r1", "keep-release", "n")
        self.assertTrue(out["ok"])
        self.assertIn("- Pangea review 1.0.1 a.py: keep-release, n (observed).", pg.read_text(encoding="utf-8"))
        closed_at = json.loads(self.p.read_text(encoding="utf-8"))["items"][0]["closed_at"]
        self.assertTrue(closed_at.startswith(today.isoformat()), closed_at)


class UpkeepPangeaReviewTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = Path(self._t.name).resolve()

    def put(self, name, doc, sub=""):
        d = self.root / REV / sub
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
        return f"{REV}/{sub + '/' if sub else ''}{name}"

    def test_constants_match_the_updater(self):
        self.assertEqual(us.PANGEA_REVIEW, pu.REVIEW)
        self.assertEqual(us.REVIEW_NAME_RE.pattern, pu.REVIEW_NAME_RE.pattern)

    def test_no_folder_or_nothing_open_is_none(self):
        self.assertIsNone(us.pangea_review(self.root))
        self.put("1.0.1-20261105-090000.json", {"items": [{"status": "kernel-bug"}]})
        self.put("1.0.0-20261104-090000.json", {"items": [{"status": "open"}]}, sub="done")
        self.assertIsNone(us.pangea_review(self.root))

    def test_files_oldest_first_by_stamp_and_number_count_of_open_items(self):
        o = {"status": "open"}
        names = ["0.3.99-20261105-080000.json", "0.3.100-20261105-090000.json", "0.3.100-20261105-090000-2.json",
                 "0.3.100-20261105-090000-10.json"]
        for n in reversed(names):
            self.put(n, {"items": [o, {"status": "keep-release"}, o]})
        self.assertEqual(us.pangea_review(self.root), {
            "id": "pangea-review", "procedure": "daily-journal", "files": [f"{REV}/{n}" for n in names],
            "count": 8})

    def test_unreadable_files_are_listed_and_add_nothing_to_the_count(self):
        bad = [self.put("1.0.1-20261105-090000.json", "{x"), self.put("1.0.2-20261106-090000.json", {"no": 1}),
               self.put("1.0.3-20261107-090000.json", {"items": 4}), self.put("1.0.4-20261108-090000.json", {"items": ["s"]})]
        self.assertEqual(us.pangea_review(self.root),
                         {"id": "pangea-review", "procedure": "daily-journal", "files": bad, "count": 0})

    def test_scan_does_not_write_bytecode(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
        code = (f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import upkeep_scan; "
                "print(sys.dont_write_bytecode)")
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.stdout.strip(), "True", p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
