"""Pangea 0.3.68 self-healing update: gaps found by mutation testing (requirement R1-R5 and the review rounds).

Unit tests of the structural merge, the hook-group merge, config.md merging, the best-effort journal line and
the replaceability rules, plus two end-to-end cases. Expected values come from the requirement, not from the code.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_pangea_update_selfheal_mut.py -v
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pangea_update as tpu  # noqa: E402

pu = tpu.pu


def cmd(name):
    return {"type": "command", "command": f"python3 .claude/hooks/{name}.py"}


def grp(matcher, *names):
    return {"matcher": matcher, "hooks": [cmd(n) for n in names]}


def jm(o, b, k):
    settled = []
    return pu._jmerge(o, b, k, (), settled), settled


class JsonMergeUnitTests(unittest.TestCase):
    def test_a_key_in_a_missing_base_merges_dicts_and_lists_as_both_added(self):
        out, settled = jm({"x": {"a": 1}, "l": [1, 2]}, {}, {"x": {"b": 2}, "l": [2, 3]})
        self.assertEqual(out, {"x": {"a": 1, "b": 2}, "l": [1, 2, 3]})
        self.assertEqual(settled, [])

    def test_a_scalar_changed_to_the_same_value_on_both_sides_is_not_reported(self):
        out, settled = jm({"n": 5}, {"n": 1}, {"n": 5})
        self.assertEqual((out, settled), ({"n": 5}, []))

    def test_an_owner_scalar_equal_to_the_base_takes_the_kernel_value(self):
        out, settled = jm({"n": 1}, {"n": 1}, {"n": 9})
        self.assertEqual((out, settled), ({"n": 9}, []))

    def test_a_double_change_reports_the_dotted_path_the_owner_value_and_the_kernel_value(self):
        out, settled = jm({"a": {"b": {"c": 2}}}, {"a": {"b": {"c": 1}}}, {"a": {"b": {"c": 3}}})
        self.assertEqual(out, {"a": {"b": {"c": 2}}})
        self.assertEqual(settled, [{"path": "a.b.c", "owner": 2, "kernel": 3}])

    def test_a_kernel_scalar_removed_from_a_list_item_the_owner_kept_unchanged_goes(self):
        out, _ = jm({"l": [1, 2, 3]}, {"l": [1, 2, 3]}, {"l": [1, 3]})
        self.assertEqual(out, {"l": [1, 3]})

    def test_duplicate_items_in_an_owner_list_appear_once(self):
        out, _ = jm({"l": [1, 1, 2]}, {"l": [1, 2]}, {"l": [1, 2]})
        self.assertEqual(out, {"l": [1, 2]})

    def test_a_kernel_item_added_twice_appears_once(self):
        out, _ = jm({"l": [1]}, {"l": [1]}, {"l": [1, 5, 5]})
        self.assertEqual(out, {"l": [1, 5]})

    def test_a_kernel_item_the_owner_already_has_is_not_added_twice(self):
        out, _ = jm({"l": [1, 7]}, {"l": [1]}, {"l": [1, 7]})
        self.assertEqual(out, {"l": [1, 7]})

    def test_a_key_the_kernel_dropped_and_the_owner_changed_stays(self):
        out, _ = jm({"a": 2, "keep": 1}, {"a": 1, "keep": 1}, {"keep": 1})
        self.assertEqual(out, {"a": 2, "keep": 1})

    def test_a_key_the_kernel_dropped_and_the_owner_left_unchanged_goes(self):
        out, _ = jm({"a": {"x": [1]}, "keep": 1}, {"a": {"x": [1]}, "keep": 1}, {"keep": 1})
        self.assertEqual(out, {"keep": 1})

    def test_a_key_new_in_the_release_is_added_but_one_the_owner_removed_is_not(self):
        out, _ = jm({"k": 1}, {"k": 1, "gone": 1}, {"k": 1, "gone": 1, "new": 2})
        self.assertEqual(out, {"k": 1, "new": 2})

    def test_a_dropped_key_with_an_emptied_security_list_goes(self):
        for empty in ([], {}, None, ""):
            base = {"permissions": {"deny": empty}, "x": 1}
            out, _ = jm(dict(base), base, {"x": 1})
            self.assertNotIn("permissions", out, empty)

    def test_a_dropped_key_holding_a_nonempty_deny_list_at_any_depth_stays(self):
        base = {"outer": {"mid": {"deny": ["D"]}}, "x": 1}
        out, _ = jm(dict(base), base, {"x": 1})
        self.assertEqual(out["outer"], {"mid": {"deny": ["D"]}})

    def test_the_four_security_lists_keep_an_item_the_kernel_removed(self):
        for key in ("deny", "denyWrite", "denyRead", "ask"):
            base = {"s": {key: ["I1", "I2"]}}
            out, _ = jm(dict(base), base, {"s": {key: ["I2"]}})
            self.assertEqual(out["s"][key], ["I1", "I2"], key)

    def test_a_plain_list_with_the_same_name_pattern_loses_a_removed_item(self):
        base = {"s": {"allow": ["I1", "I2"]}}
        out, _ = jm(dict(base), base, {"s": {"allow": ["I2"]}})
        self.assertEqual(out["s"]["allow"], ["I2"])

    def test_a_guard_shaped_entry_outside_hooks_is_not_protected(self):
        guard = {"command": "python3 x-guard.py"}
        base = {"other": [guard, "z"]}
        out, _ = jm(dict(base), base, {"other": ["z"]})
        self.assertEqual(out["other"], ["z"])
        base = {"other": {"k": [guard]}, "x": 1}
        out, _ = jm(dict(base), base, {"x": 1})
        self.assertNotIn("other", out)

    def test_a_flat_hook_entry_with_a_guard_command_survives_a_kernel_removal(self):
        guard = {"command": "python3 .claude/hooks/agent-guard.py"}
        fmt = {"command": "python3 .claude/hooks/fmt.py"}
        base = {"hooks": {"Stop": [guard, fmt]}}
        out, _ = jm(dict(base), base, {"hooks": {"Stop": []}})
        self.assertEqual(out["hooks"]["Stop"], [guard])

    def test_a_group_whose_nested_command_names_a_guard_survives_and_other_groups_go(self):
        base = {"hooks": {"Stop": [grp("A", "agent-guard"), grp("B", "fmt")]}}
        out, _ = jm(dict(base), base, {"hooks": {"Stop": [grp("C", "c")]}})
        self.assertEqual([g["matcher"] for g in out["hooks"]["Stop"]], ["A", "C"])

    def test_guard_entries_that_are_not_dicts_or_have_odd_shapes_do_not_raise(self):
        base = {"hooks": {"Stop": ["raw", {"hooks": "nope", "command": None}, {"hooks": ["x"]}]}}
        out, _ = jm(dict(base), base, {"hooks": {"Stop": []}})
        self.assertEqual(out["hooks"]["Stop"], [])


class HookGroupUnitTests(unittest.TestCase):
    def test_a_group_without_a_matcher_is_the_same_group_as_an_empty_matcher(self):
        base = {"hooks": {"Stop": [{"hooks": [cmd("a")]}]}}
        ours = {"hooks": {"Stop": [{"hooks": [cmd("a"), cmd("mine")]}]}}
        theirs = {"hooks": {"Stop": [{"matcher": "", "hooks": [cmd("a"), cmd("new")]}]}}
        groups = pu._jmerge(ours, base, theirs, (), [])["hooks"]["Stop"]
        self.assertEqual(len(groups), 1, groups)
        self.assertEqual([h["command"].split("/")[-1] for h in groups[0]["hooks"]], ["a.py", "mine.py", "new.py"])

    def test_hook_groups_is_none_unless_every_item_is_a_group_with_a_text_matcher(self):
        ok = [grp("A", "a")]
        self.assertIsNone(pu._hook_groups(ok, ["raw"], ok))
        self.assertIsNone(pu._hook_groups(ok, [{"matcher": "A", "hooks": "x"}], ok))
        self.assertIsNone(pu._hook_groups(ok, [{"matcher": 5, "hooks": []}], ok))
        self.assertIsNone(pu._hook_groups(ok, [{"matcher": ["A"], "hooks": []}], ok))
        self.assertIsNone(pu._hook_groups(ok, [{"hooks": []}, {"matcher": "", "hooks": []}], ok))
        o, b, k = pu._hook_groups(ok, [], [{"hooks": []}])
        self.assertEqual((list(o), list(b), list(k)), (["A"], [], [""]))

    def test_a_group_the_kernel_dropped_and_the_owner_changed_stays_but_an_unchanged_one_goes(self):
        base = {"hooks": {"Pre": [grp("A", "a"), grp("B", "b"), grp("C", "c")]}}
        ours = {"hooks": {"Pre": [grp("A", "a", "mine"), grp("B", "b"), grp("C", "c")]}}
        theirs = {"hooks": {"Pre": [grp("C", "c")]}}
        out = pu._jmerge(ours, base, theirs, (), [])["hooks"]["Pre"]
        self.assertEqual([g["matcher"] for g in out], ["A", "C"])
        self.assertEqual(out[0], grp("A", "a", "mine"))

    def test_a_group_the_owner_removed_stays_removed_and_a_new_kernel_group_comes_last(self):
        base = {"hooks": {"Pre": [grp("A", "a"), grp("B", "b")]}}
        ours = {"hooks": {"Pre": [grp("B", "b")]}}
        theirs = {"hooks": {"Pre": [grp("A", "a"), grp("B", "b"), grp("N", "n")]}}
        out = pu._jmerge(ours, base, theirs, (), [])["hooks"]["Pre"]
        self.assertEqual([g["matcher"] for g in out], ["B", "N"])

    def test_a_group_both_sides_added_with_the_same_matcher_is_merged_once(self):
        base = {"hooks": {"Pre": []}}
        ours = {"hooks": {"Pre": [grp("N", "mine")]}}
        theirs = {"hooks": {"Pre": [grp("N", "new")]}}
        out = pu._jmerge(ours, base, theirs, (), [])["hooks"]["Pre"]
        self.assertEqual(len(out), 1, out)
        self.assertEqual({h["command"].split("/")[-1] for h in out[0]["hooks"]}, {"mine.py", "new.py"})

    def test_a_scalar_both_sides_changed_inside_a_hook_group_is_reported_under_its_path(self):
        base = {"hooks": {"Pre": [{"matcher": "A", "timeout": 1, "hooks": []}]}}
        ours = {"hooks": {"Pre": [{"matcher": "A", "timeout": 2, "hooks": []}]}}
        theirs = {"hooks": {"Pre": [{"matcher": "A", "timeout": 3, "hooks": []}]}}
        settled = []
        out = pu._jmerge(ours, base, theirs, (), settled)
        self.assertEqual(out["hooks"]["Pre"][0]["timeout"], 2)
        self.assertEqual(len(settled), 1, settled)
        self.assertEqual(settled[0]["path"], "hooks.Pre.timeout")
        self.assertEqual((settled[0]["owner"], settled[0]["kernel"]), (2, 3))


class JsonShapeUnitTests(unittest.TestCase):
    def test_list_items_that_only_differ_in_key_order_are_the_same_item(self):
        x, x2, y = {"a": 1, "b": 2}, {"b": 2, "a": 1}, {"c": 3}
        out, settled = jm({"l": [x, y]}, {"l": [x, y]}, {"l": [x2, y]})
        self.assertEqual(out, {"l": [x, y]})
        self.assertEqual(list(out["l"][0]), ["a", "b"])  # the owner's own item, in its own place
        self.assertEqual(out["l"][1], y)
        self.assertEqual(settled, [])

    def test_a_dict_the_base_held_as_a_scalar_is_a_double_change_not_a_crash(self):
        out, settled = jm({"x": {"a": 1}}, {"x": 5}, {"x": {"b": 2}})
        self.assertEqual(out, {"x": {"a": 1}})
        self.assertEqual(settled, [{"path": "x", "owner": {"a": 1}, "kernel": {"b": 2}}])

    def test_a_list_the_base_held_as_a_scalar_is_a_double_change_not_a_crash(self):
        out, settled = jm({"x": [1]}, {"x": 5}, {"x": [2]})
        self.assertEqual(out, {"x": [1]})
        self.assertEqual(settled, [{"path": "x", "owner": [1], "kernel": [2]}])

    def test_a_value_the_kernel_turned_from_a_dict_into_a_list_is_taken_when_the_owner_left_it(self):
        out, settled = jm({"x": {"a": 1}}, {"x": {"a": 1}}, {"x": [1]})
        self.assertEqual((out, settled), ({"x": [1]}, []))
        out, settled = jm({"x": [1]}, {"x": [1]}, {"x": {"a": 1}})
        self.assertEqual((out, settled), ({"x": {"a": 1}}, []))


class MergeStructuralUnitTests(unittest.TestCase):
    def ms(self, rel, o, b, k):
        return pu.merge_structural(rel, o.encode(), b.encode(), k.encode(), Path("."), None)

    @staticmethod
    def conf(d, prose="P.", trailer="T.", indent=2):
        return f"# C\n\n{prose}\n\n```json brain-config\n{json.dumps(d, indent=indent)}\n```\n\n{trailer}\n"

    def test_a_file_that_is_neither_json_nor_config_is_not_merged(self):
        self.assertIsNone(self.ms("AGENTS.md", "{}", "{}", "{}"))
        self.assertIsNone(self.ms("x.py", "{}", "{}", "{}"))

    def test_bytes_that_are_not_utf8_are_not_merged(self):
        self.assertIsNone(pu.merge_structural("a.json", b"\xff", b"{}", b"{}", Path("."), None))
        self.assertIsNone(pu.merge_structural("a.json", b"{}", b"\xff", b"{}", Path("."), None))
        self.assertIsNone(pu.merge_structural("a.json", b"{}", b"{}", b"\xff", Path("."), None))

    def test_json_with_a_side_that_does_not_parse_is_not_merged(self):
        self.assertIsNone(self.ms("a.json", "{bad", "{}", "{}"))
        self.assertIsNone(self.ms("a.json", "{}", "{bad", "{}"))
        self.assertIsNone(self.ms("a.json", "{}", "{}", "{bad"))

    def test_json_output_follows_the_releases_indent_and_ends_with_one_newline(self):
        k = json.dumps({"a": 1, "k": 1}, indent=4) + "\n"
        out, settled = self.ms("a.json", json.dumps({"a": 1, "o": 1}, indent=2) + "\n",
                               json.dumps({"a": 1}, indent=2) + "\n", k)
        self.assertEqual(json.loads(out), {"a": 1, "o": 1, "k": 1})
        self.assertEqual(out.decode(), json.dumps({"a": 1, "o": 1, "k": 1}, indent=4) + "\n")
        self.assertEqual(settled, [])

    def test_json_keeps_non_ascii_text_unescaped(self):
        out, _ = self.ms("a.json", '{"n": "caffè"}\n', '{"n": "x"}\n', '{"n": "x", "k": 1}\n')
        self.assertIn("caffè", out.decode("utf-8"))

    def test_config_without_a_block_on_any_side_is_not_merged(self):
        c = self.conf({"a": 1})
        for o, b, k in (("# no block\n", c, c), (c, "# no block\n", c), (c, c, "# no block\n")):
            self.assertIsNone(self.ms(pu.CONFIG_REL, o, b, k))

    def test_config_block_that_is_not_json_is_not_merged(self):
        c = self.conf({"a": 1})
        bad = "# C\n\n```json brain-config\n{bad\n```\n"
        self.assertIsNone(self.ms(pu.CONFIG_REL, bad, c, c))
        self.assertIsNone(self.ms(pu.CONFIG_REL, c, c, bad))

    def test_config_prose_edited_by_the_owner_only_is_kept(self):
        base = self.conf({"a": 1})
        own = self.conf({"a": 1, "o": 1}, prose="Mine.", trailer="Mine too.")
        ker = self.conf({"a": 1, "k": 1})
        out, _ = self.ms(pu.CONFIG_REL, own, base, ker)
        text = out.decode()
        self.assertIn("Mine.", text)
        self.assertIn("Mine too.", text)
        self.assertNotIn("P.", text)
        got = json.loads(pu.CONFIG_BLOCK_RE.search(text).group(1))
        self.assertEqual(got, {"a": 1, "o": 1, "k": 1})

    def test_config_prose_edited_by_the_kernel_only_follows_the_release(self):
        base = self.conf({"a": 1})
        own = self.conf({"a": 1, "o": 1})
        ker = self.conf({"a": 1, "k": 1}, prose="Kernel.", trailer="Kernel trailer.")
        out, _ = self.ms(pu.CONFIG_REL, own, base, ker)
        self.assertIn("Kernel.", out.decode())
        self.assertIn("Kernel trailer.", out.decode())
        self.assertNotIn("P.", out.decode())

    def test_config_prose_edited_by_both_sides_is_not_merged(self):
        base = self.conf({"a": 1})
        self.assertIsNone(self.ms(pu.CONFIG_REL, self.conf({"a": 1}, prose="Mine."), base,
                                  self.conf({"a": 1}, prose="Kernel.")))
        self.assertIsNone(self.ms(pu.CONFIG_REL, self.conf({"a": 1}, trailer="Mine."), base,
                                  self.conf({"a": 1}, trailer="Kernel.")))

    def test_config_prose_both_sides_changed_the_same_way_is_not_a_conflict(self):
        base = self.conf({"a": 1})
        same = self.conf({"a": 1, "o": 1}, prose="Same.")
        out, _ = self.ms(pu.CONFIG_REL, same, base, self.conf({"a": 1, "k": 1}, prose="Same."))
        self.assertIn("Same.", out.decode())

    def test_config_block_is_written_back_with_the_releases_indent_and_settles_are_reported(self):
        base = self.conf({"a": {"n": 1}}, indent=2)
        own = self.conf({"a": {"n": 2}}, indent=2)
        ker = self.conf({"a": {"n": 3}, "k": 1}, indent=4)
        out, settled = self.ms(pu.CONFIG_REL, own, base, ker)
        block = pu.CONFIG_BLOCK_RE.search(out.decode()).group(1)
        self.assertEqual(block, json.dumps({"a": {"n": 2}, "k": 1}, indent=4))
        self.assertEqual(settled, [{"path": "a.n", "owner": 2, "kernel": 3}])
        self.assertTrue(out.decode().endswith("T.\n"))
        self.assertTrue(out.decode().startswith("# C\n\nP.\n\n```json brain-config\n"))

    def test_a_config_block_default_indent_is_two_when_the_release_block_is_flat(self):
        flat = "# C\n\n```json brain-config\n{}\n```\n"
        out, _ = self.ms(pu.CONFIG_REL, flat.replace("{}", '{"o": {"x": 1}}'), flat, flat.replace("{}", '{"k": 1}'))
        block = pu.CONFIG_BLOCK_RE.search(out.decode()).group(1)
        self.assertEqual(block, json.dumps({"o": {"x": 1}, "k": 1}, indent=2))

    def test_indent_of_reads_the_first_indented_line_and_defaults_to_two(self):
        self.assertEqual(pu._indent_of('{\n    "a": 1\n}\n'), 4)
        self.assertEqual(pu._indent_of('[\n   1\n]\n'), 3)
        self.assertEqual(pu._indent_of("{}\n"), 2)
        self.assertEqual(pu._indent_of('x {\n    "a": 1\n}\n'), 2)


class TagOidUnitTests(tpu.PangeaBase):
    def test_a_kept_tag_is_found_only_when_asked_and_a_live_tag_wins(self):
        self.release("1.0.0", self.v1)
        self.install()
        bare = tpu.pu.fetch_releases(self.brain, str(self.repo), tpu.GIT_ENV)
        live = tpu.git(bare, "rev-parse", "refs/tags/v1.0.0").strip()
        self.assertEqual(pu.tag_oid(bare, "v1.0.0", tpu.GIT_ENV), live)
        self.assertEqual(pu.tag_oid(bare, "v1.0.0", tpu.GIT_ENV, kept=True), live)
        self.assertIsNone(pu.tag_oid(bare, "v9.9.9", tpu.GIT_ENV, kept=True))
        # only the kept copy is left
        tpu.git(bare, "tag", "-d", "v1.0.0")
        self.assertIsNone(pu.tag_oid(bare, "v1.0.0", tpu.GIT_ENV))
        self.assertEqual(pu.tag_oid(bare, "v1.0.0", tpu.GIT_ENV, kept=True), live)

    def test_the_kept_copies_are_only_release_tags_and_hold_the_tags_object(self):
        self.release("1.0.0", self.v1)
        self.install()
        bare = tpu.pu.fetch_releases(self.brain, str(self.repo), tpu.GIT_ENV)
        tpu.git(bare, "tag", "not-a-release", "v1.0.0^{commit}")
        pu._keep_tags(bare, tpu.GIT_ENV)
        kept = tpu.git(bare, "for-each-ref", "--format=%(refname:strip=2) %(objectname)", pu.KEPT_REFS).strip().split("\n")
        live = tpu.git(bare, "rev-parse", "refs/tags/v1.0.0").strip()
        self.assertEqual(kept, [f"v1.0.0 {live}"])


class JournalLineBestEffortTests(unittest.TestCase):
    def page(self, root, text=None, raw=None):
        today = dt.date(2026, 12, 10)
        page = root / "journal" / "2026" / "12" / "2026-12-10.md"
        page.parent.mkdir(parents=True)
        if raw is not None:
            page.write_bytes(raw)
        else:
            page.write_text(text, encoding="utf-8")
        return today, page

    def test_a_page_with_a_log_section_gets_the_line(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            today, page = self.page(root, "# Day\n\n## Log\n\n- first.\n\n## Closing\n")
            self.assertTrue(pu.journal_line(root, {}, today, "- Pangea line."))
            self.assertIn("- Pangea line.", page.read_text(encoding="utf-8"))

    def test_a_page_that_is_not_utf8_is_skipped_without_raising(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            today, page = self.page(root, raw=b"# Day\n\n## Log\n\n\xff\xfe\n")
            self.assertIs(pu.journal_line(root, {}, today, "- Pangea line."), False)
            self.assertEqual(page.read_bytes(), b"# Day\n\n## Log\n\n\xff\xfe\n")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads anything")
    def test_a_page_this_process_cannot_read_or_write_is_skipped_without_raising(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            today, page = self.page(root, "# Day\n\n## Log\n\n- first.\n\n## Closing\n")
            page.chmod(0)
            try:
                self.assertIs(pu.journal_line(root, {}, today, "- Pangea line."), False)
            finally:
                page.chmod(0o644)
            self.assertNotIn("Pangea line", page.read_text(encoding="utf-8"))

    def test_a_missing_page_is_false(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIs(pu.journal_line(Path(d), {}, dt.date(2026, 12, 10), "- x"), False)

    def test_the_journal_folder_comes_from_the_config(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            page = root / "diary" / "2026" / "12" / "2026-12-10.md"
            page.parent.mkdir(parents=True)
            page.write_text("## Log\n\n- a.\n\n## Closing\n", encoding="utf-8")
            self.assertTrue(pu.journal_line(root, {"paths": {"journal": "diary"}}, dt.date(2026, 12, 10), "- b."))
            self.assertIn("- b.", page.read_text(encoding="utf-8"))


class ReplaceableMoreTests(unittest.TestCase):
    def test_every_security_name_part_blocks_replacement_whatever_the_case(self):
        for part in pu.SECURITY_NAME_PARTS:
            self.assertFalse(pu.replaceable(f"tools/my_{part}_x.py"), part)
            self.assertFalse(pu.replaceable(f"tools/My_{part.upper()}.sh"), part)
        self.assertEqual(len(pu.SECURITY_NAME_PARTS), len(set(pu.SECURITY_NAME_PARTS)))

    def test_a_directory_name_with_a_security_word_does_not_block(self):
        self.assertTrue(pu.replaceable("guard/tools/run.py"))
        self.assertTrue(pu.replaceable("secret/tools/run.sh"))

    def test_only_py_and_sh_files_are_replaceable(self):
        for rel in ("tools/a.py", "tools/a.sh"):
            self.assertTrue(pu.replaceable(rel), rel)
        for rel in ("tools/a.md", "tools/a.json", "tools/a.txt", "tools/a.pyc", "tools/py", "tools/a.sh.bak"):
            self.assertFalse(pu.replaceable(rel), rel)

    def test_every_protected_folder_blocks_replacement(self):
        for top in ("journal", "raw", "memory", "wiki"):
            self.assertFalse(pu.replaceable(f"{top}/a.py"), top)
            self.assertFalse(pu.replaceable(f"{top}/deep/a.sh"), top)
        for rel in (".github/a.py", ".github/workflows/x.sh", ".claude/hooks/a.py", ".claude/hooks/_lib/x.sh"):
            self.assertFalse(pu.replaceable(rel), rel)

    def test_a_similar_folder_name_is_not_protected(self):
        for rel in ("journals/a.py", "memory.py", "wikis/a.sh", "rawdata/a.py", ".claude/hooksx/a.py",
                    ".github.py", ".claude/skills/hooks/a.py"):
            self.assertTrue(pu.replaceable(rel), rel)

    def test_security_text_matches_each_word_in_any_case_in_str_and_bytes(self):
        for word in ("redact", "REDACT", "Secret", "credential", "CREDENTIALS"):
            self.assertTrue(pu.security_text(f"x {word} y"), word)
            self.assertTrue(pu.security_text(f"x {word} y".encode()), word)
        self.assertFalse(pu.security_text("plain code\n"))
        self.assertTrue(pu.security_text(b"\xff redact"))  # undecodable bytes never hide the word

    def test_local_copy_name_has_the_date_and_counts_up_from_two(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            day = dt.date(2026, 1, 2)
            self.assertEqual(pu.local_copy(root, "t/a.py", day, set()), "t/a.py.local-20260102")
            self.assertEqual(pu.local_copy(root, "t/a.py", day, {"t/a.py.local-20260102"}),
                             "t/a.py.local-20260102-2")
            (root / "t").mkdir()
            (root / "t/a.py.local-20260102-2").symlink_to("nowhere")  # a dangling link still counts as taken
            self.assertEqual(pu.local_copy(root, "t/a.py", day, {"t/a.py.local-20260102"}),
                             "t/a.py.local-20260102-3")


class IgnoredPathsUnitTests(unittest.TestCase):
    def test_only_ignored_paths_are_returned_and_none_ignored_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tpu.git(root, "init", "-q")
            (root / ".gitignore").write_text("/a.txt\n*.log\n", encoding="utf-8")
            got = pu.ignored_paths(root, ["a.txt", "b.txt", "dir/x.log", "dir/y.txt"], tpu.GIT_ENV)
            self.assertEqual(got, {"a.txt", "dir/x.log"})
            self.assertEqual(pu.ignored_paths(root, ["b.txt"], tpu.GIT_ENV), set())
            self.assertEqual(pu.ignored_paths(root, iter(["a.txt"]), tpu.GIT_ENV), {"a.txt"})


class ReplacementEndToEndTests(tpu.PangeaBase):
    """R4 edges: replacement is not tried when the owner's file breaks nothing, and it is reported."""
    BASE = "".join(f"l{i} = {i}\n" for i in range(1, 11))
    OWNER = BASE.replace("l1 = 1\n", "l1 = 'OWNERBAD'\n")
    KERNEL = BASE.replace("l10 = 10\n", "l10 = 100\n")
    PROBE = ("import unittest\nfrom pathlib import Path\n"
             "ROOT = Path(__file__).resolve().parents[3]\nRELS = RELS_LIST\n"
             "class OwnerProbe(unittest.TestCase):\n    def test_owner_probe(self):\n        for rel in RELS:\n"
             "            self.assertNotIn('OWNERBAD', (ROOT / rel).read_text(encoding='utf-8'), rel)\n")
    PROBE_REL = ".brain/evals/hooks/test_owner.py"

    def probe(self, *rels):
        return self.PROBE.replace("RELS_LIST", repr(list(rels)))

    def test_an_owner_edit_that_breaks_nothing_merges_and_is_never_replaced(self):
        rel = ".claude/skills/s/scripts/a.py"
        files = {**self.v1, rel: self.BASE}
        self.release("1.0.0", files)
        self.install()
        (self.brain / rel).write_text(self.OWNER, encoding="utf-8")
        self.commit_brain("owner edit")
        self.release("1.0.1", {**files, rel: self.KERNEL})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["replaced"], [], r)
        self.assertIn(rel, r["merged"], r)
        self.assertIn("OWNERBAD", self.text(rel))
        self.assertIn("l10 = 100", self.text(rel))
        self.assertEqual(list((self.brain / ".claude/skills/s/scripts").glob("*.local-*")), [])

    def test_a_replacement_is_listed_in_the_commit_body_and_not_under_merged(self):
        rel = ".claude/skills/s/scripts/a.py"
        files = {**self.v1, rel: self.BASE}
        self.release("1.0.0", files)
        self.install()
        (self.brain / rel).write_text(self.OWNER, encoding="utf-8")
        self.commit_brain("owner edit")
        self.release("1.0.1", {**files, rel: self.KERNEL, self.PROBE_REL: self.probe(rel)})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["replaced"], [rel], r)
        self.assertNotIn(rel, r["merged"] + r["conflicts"], r)
        self.assertNotIn(rel, self.lock().get("held", {}))
        body = tpu.git(self.brain, "log", "-1", "--format=%B")
        self.assertIn("replaced: " + rel, body)

    def test_a_release_failure_is_listed_in_the_commit_body(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".brain/evals/hooks/test_rel.py": tpu.FAILING_TEST})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertIn("release_failures: ", tpu.git(self.brain, "log", "-1", "--format=%B"))

    def test_the_copy_is_dated_with_the_day_of_the_update(self):
        rel = ".claude/skills/s/scripts/a.py"
        files = {**self.v1, rel: self.BASE}
        self.release("1.0.0", files)
        self.install()
        (self.brain / rel).write_text(self.OWNER, encoding="utf-8")
        self.commit_brain("owner edit")
        self.release("1.0.1", {**files, rel: self.KERNEL, self.PROBE_REL: self.probe(rel)})
        r = self.update()  # the test's clock is 2026-11-05
        self.assertEqual(r["replaced"], [rel], r)
        self.assertEqual(self.text(rel + ".local-20261105"), self.OWNER)

    def test_the_lock_keeps_its_one_space_json_format(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self.assertEqual(self.update()["result"], "updated")
        text = (self.brain / pu.LOCK).read_text(encoding="utf-8")
        self.assertEqual(text, json.dumps(json.loads(text), indent=1, ensure_ascii=False) + "\n")
        self.assertTrue(text.startswith('{\n "'), text[:8])

    def test_a_json_file_with_no_merge_base_anywhere_is_a_conflict_not_a_crash(self):
        rel = ".claude/settings.json"
        base = json.dumps({"a": 1, "zz": 0}, indent=2) + "\n"
        self.release("1.0.0", {**self.v1, rel: base})
        self.install()
        (self.brain / rel).write_text(json.dumps({"a": 1, "zz": 0, "own": 1}, indent=2) + "\n", encoding="utf-8")
        self.commit_brain("owner edit")
        root = tpu.git(self.brain, "rev-list", "--max-parents=0", "HEAD").strip()
        tpu.git(self.brain, "reset", "-q", "--soft", root)
        tpu.git(self.brain, "commit", "-q", "--amend", "-m", "one commit")  # no commit holds the released text
        self.assertEqual(self.update(force=True)["result"], "up-to-date")  # the cache exists
        bare = self.brain / pu.RUNTIME / "repo.git"
        tpu.git(bare, "update-ref", "-d", pu.KEPT_REFS + "v1.0.0")
        tpu.git(bare, "tag", "-d", "v1.0.0")  # the cache has no copy of the base release at all
        tpu.git(self.repo, "tag", "-d", "v1.0.0")
        self.release("1.0.1", {**self.v1, rel: json.dumps({"a": 1, "zz": 0, "kern": 1}, indent=2) + "\n"})
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertIn(rel, r["conflicts"], r)
        self.assertNotIn(rel, r["merged"], r)
        self.assertEqual(json.loads(self.text(rel)), {"a": 1, "zz": 0, "own": 1})

    def test_a_failure_the_brain_already_had_is_not_listed_as_a_release_failure(self):
        rel = ".claude/skills/s/scripts/a.py"
        old_rel = ".brain/evals/hooks/test_old_fail.py"
        files = {**self.v1, rel: self.BASE, old_rel: tpu.FAILING_TEST}
        self.release("1.0.0", files)
        self.install()
        (self.brain / rel).write_text(self.OWNER, encoding="utf-8")
        self.commit_brain("owner edit")
        self.release("1.0.1", {**files, rel: self.KERNEL, self.PROBE_REL: self.probe(rel),
                               ".brain/evals/hooks/test_new_fail.py": tpu.FAILING_TEST})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["replaced"], [rel], r)
        listed = json.dumps(r["release_failures"])
        self.assertIn("test_new_fail", listed)
        self.assertNotIn("test_old_fail", listed)

    def test_a_security_named_owner_file_never_gives_way_even_when_it_alone_breaks_the_tests(self):
        rel = ".claude/skills/s/scripts/my_sandbox_tool.py"
        files = {**self.v1, rel: self.BASE}
        self.release("1.0.0", files)
        self.install()
        (self.brain / rel).write_text(self.OWNER, encoding="utf-8")
        self.commit_brain("owner edit")
        head = tpu.git(self.brain, "rev-parse", "HEAD").strip()
        self.release("1.0.1", {**files, rel: self.KERNEL, self.PROBE_REL: self.probe(rel)})
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(self.text(rel), self.OWNER)
        self.assertEqual(tpu.git(self.brain, "rev-parse", "HEAD").strip(), head)


if __name__ == "__main__":
    unittest.main()
