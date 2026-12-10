"""Pangea 0.3.68 self-healing updates (requirement R1-R5, pangea-0368-requirement.md).

Throwaway brains and signed release repos, built with the helpers of test_pangea_update (reached through the
module, so its test classes are not collected twice). No network.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_pangea_update_selfheal.py -v
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pangea_update as tpu  # noqa: E402


class AcceptanceTagCacheTests(tpu.PangeaBase):
    """R1: release tags are never pruned from the brain's cache. Code review round 2: they are kept under
    KEPT_REFS, read only as merge bases; refs/tags follows the remote, so a withdrawn release is never applied."""

    def setUp(self):
        super().setUp()
        self.release("1.0.0", self.v1)
        self.install()

    def fetch(self):
        return tpu.pu.fetch_releases(self.brain, str(self.repo), tpu.GIT_ENV)

    def tags(self, repo):
        """The kept release tags (merge bases)."""
        return set(tpu.git(repo, "for-each-ref", "--format=%(refname:strip=2)", tpu.pu.KEPT_REFS).split())

    def live(self, repo):
        return set(tpu.git(repo, "tag", "-l").split())

    def test_tag_deleted_on_the_remote_stays_in_the_cache(self):
        self.release("1.0.1", {**self.v1, ".claude/skills/s/scripts/a.py": "x = 2\n"})
        bare = self.fetch()
        self.assertEqual(self.tags(bare), {"v1.0.0", "v1.0.1"})
        tpu.git(self.repo, "tag", "-d", "v1.0.0")
        bare = self.fetch()
        self.assertEqual(self.tags(bare), {"v1.0.0", "v1.0.1"})
        self.assertEqual(self.live(bare), {"v1.0.1"})  # a withdrawn release is no candidate
        self.assertIsNone(tpu.pu.tag_oid(bare, "v1.0.0", tpu.GIT_ENV))
        oid = tpu.pu.tag_oid(bare, "v1.0.0", tpu.GIT_ENV, kept=True)
        self.assertTrue(oid and tpu.pu.tag_trusted(self.brain, bare, "v1.0.0", tpu.GIT_ENV, oid))

    def test_every_tag_deleted_on_the_remote_stays(self):
        bare = self.fetch()
        tpu.git(self.repo, "tag", "-d", "v1.0.0")
        self.assertEqual(self.tags(self.fetch()), {"v1.0.0"})
        self.assertEqual(self.tags(bare), {"v1.0.0"})

    def test_tag_moved_on_the_remote_is_fetched_again(self):
        self.release("1.0.1", {**self.v1, ".claude/skills/s/scripts/a.py": "x = 2\n"})
        bare = self.fetch()
        old = tpu.git(bare, "rev-parse", "refs/tags/v1.0.1").strip()
        tpu.git(self.repo, "tag", "-d", "v1.0.1")
        self.release("1.0.1", {**self.v1, ".claude/skills/s/scripts/a.py": "x = 3\n"})
        bare = self.fetch()
        new = tpu.git(bare, "rev-parse", "refs/tags/v1.0.1").strip()
        self.assertNotEqual(new, old)
        self.assertEqual(new, tpu.git(self.repo, "rev-parse", "refs/tags/v1.0.1").strip())

    def test_trust_is_still_decided_by_the_signature_after_a_move(self):
        self.release("1.0.1", {**self.v1, ".claude/skills/s/scripts/a.py": "x = 2\n"})
        bare = self.fetch()
        self.assertTrue(tpu.pu.tag_trusted(self.brain, bare, "v1.0.1", tpu.GIT_ENV))
        tpu.git(self.repo, "tag", "-d", "v1.0.1")
        self.tag("v1.0.1", "forged", key=None)
        bare = self.fetch()
        self.assertFalse(tpu.pu.tag_trusted(self.brain, bare, "v1.0.1", tpu.GIT_ENV))

    def test_merge_base_comes_from_the_cached_tag_when_the_remote_dropped_it(self):
        """No commit of the brain holds the release text and the remote lost the base tag: only the cache has it."""
        (self.brain / "doc.md").write_text(tpu.DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        root = tpu.git(self.brain, "rev-list", "--max-parents=0", "HEAD").strip()
        tpu.git(self.brain, "reset", "-q", "--soft", root)
        tpu.git(self.brain, "commit", "-q", "--amend", "-m", "one commit")
        self.assertEqual(self.update(force=True)["result"], "up-to-date")  # the cache exists
        tpu.git(self.repo, "tag", "-d", "v1.0.0")
        self.release("1.0.1", {**self.v1, "doc.md": tpu.DOC_V1.replace("line 10\n", "line 10 (kernel)\n")})
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["merged"], ["doc.md"], r)
        self.assertEqual(r["conflicts"], [], r)
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertIn("line 10 (kernel)", self.text("doc.md"))


class AcceptanceStructuralMergeTests(tpu.PangeaBase):
    """R2: structural merge of JSON kernel files when the text merge is not clean.

    Every scenario makes the text merge unclean on purpose: owner and kernel both append a different key after
    the last key of the top object."""
    REL = ".claude/settings.json"
    GUARD = {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 .claude/hooks/agent-guard.py"}]}
    FMT = {"matcher": "Edit", "hooks": [{"type": "command", "command": "python3 .claude/hooks/fmt.py"}]}
    NEWHOOK = {"matcher": "Write", "hooks": [{"type": "command", "command": "python3 .claude/hooks/new.py"}]}

    def base(self):
        d = {"permissions": {"deny": ["D1", "D2"], "ask": ["A1", "A2"], "allow": ["W1", "W2", "W3"]}}
        d.update({f"fa{i}": 0 for i in range(4)})
        d["sandbox"] = {"filesystem": {"denyWrite": ["P1", "P2"], "denyRead": ["R1", "R2"]}}
        d.update({f"fb{i}": 0 for i in range(4)})
        d["hooks"] = {"PreToolUse": [self.GUARD, self.FMT]}
        d.update({f"fc{i}": 0 for i in range(4)})
        d["scalars"] = {"delay_hours": 48, "s_owner": "base", "s_kernel": "base", "s_same": "base"}
        d.update({f"fd{i}": 0 for i in range(4)})
        d["zz_last"] = 0
        return d

    @staticmethod
    def dump(obj, indent=2):
        return json.dumps(obj, indent=indent) + "\n"

    def merge(self, owner_edit, kernel_edit, rel=None, indent=2):
        """Release 1.0.0 holds the base, the owner commits owner_edit(base), release 1.0.1 holds kernel_edit(base)."""
        rel = rel or self.REL
        base = self.base()
        self.release("1.0.0", {**self.v1, rel: self.dump(base, indent)})
        self.install()
        own = copy.deepcopy(base)
        owner_edit(own)
        own["zz_owner"] = 1
        (self.brain / rel).write_text(self.dump(own, indent), encoding="utf-8")
        self.commit_brain()
        ker = copy.deepcopy(base)
        kernel_edit(ker)
        ker["zz_kernel"] = 1
        self.kernel_text = self.dump(ker, indent)
        self.release("1.0.1", {**self.v1, rel: self.kernel_text})
        r = self.update()
        return r, json.loads(self.text(rel))

    def assert_merged(self, r, rel=None):
        rel = rel or self.REL
        self.assertEqual(r["result"], "updated", r)
        self.assertIn(rel, r["merged"], r)
        self.assertNotIn(rel, r["conflicts"], r)
        self.assertEqual(self.lock()["files"][rel], tpu.sha(self.kernel_text.encode()))
        self.assertNotIn(rel, self.lock().get("held", {}))

    def commands(self, out):
        return [h["command"] for e in out["hooks"]["PreToolUse"] for h in e["hooks"]]

    @staticmethod
    def nothing(d):
        pass

    def test_keys_added_by_either_side_all_survive(self):
        def owner(d):
            d["own_top"] = 1
            d["scalars"]["own_nested"] = "o"

        def kernel(d):
            d["kern_top"] = 2
            d["scalars"]["kern_nested"] = "k"
        r, out = self.merge(owner, kernel)
        self.assert_merged(r)
        self.assertEqual((out["own_top"], out["kern_top"]), (1, 2))
        self.assertEqual((out["scalars"]["own_nested"], out["scalars"]["kern_nested"]), ("o", "k"))
        self.assertEqual((out["zz_owner"], out["zz_kernel"]), (1, 1))

    def test_key_the_owner_removed_stays_removed(self):
        r, out = self.merge(lambda d: (d.pop("fb1"), d["scalars"].pop("s_kernel")),
                            lambda d: d.update(kern_top=1))
        self.assert_merged(r)
        self.assertNotIn("fb1", out)
        self.assertNotIn("s_kernel", out["scalars"])
        self.assertEqual(out["kern_top"], 1)

    def test_key_the_kernel_removed_goes_unless_the_owner_changed_it(self):
        r, out = self.merge(lambda d: d.update(fa2=5), lambda d: (d.pop("fa1"), d.pop("fa2")))
        self.assert_merged(r)
        self.assertNotIn("fa1", out)
        self.assertEqual(out["fa2"], 5)

    def test_list_keeps_owner_order_and_appends_kernel_items(self):
        r, out = self.merge(lambda d: d["permissions"].update(allow=["W3", "W1", "W2", "OWN"]),
                            lambda d: d["permissions"]["allow"].append("KERN"))
        self.assert_merged(r)
        self.assertEqual(out["permissions"]["allow"], ["W3", "W1", "W2", "OWN", "KERN"])

    def test_list_item_the_kernel_removed_goes_and_owner_items_stay(self):
        def owner(d):
            d["permissions"]["allow"].append("OWN")
            d["hooks"]["PreToolUse"].append(self.NEWHOOK)  # an owner entry in the same list
        r, out = self.merge(owner, lambda d: (d["permissions"]["allow"].remove("W2"),
                                              d["hooks"]["PreToolUse"].remove(self.FMT)))
        self.assert_merged(r)
        self.assertEqual(out["permissions"]["allow"], ["W1", "W3", "OWN"])
        self.assertEqual(self.commands(out), ["python3 .claude/hooks/agent-guard.py", "python3 .claude/hooks/new.py"])

    def test_list_item_the_owner_removed_stays_removed_and_kernel_additions_come(self):
        r, out = self.merge(lambda d: d["permissions"]["allow"].remove("W1"),
                            lambda d: d["permissions"]["allow"].append("W4"))
        self.assert_merged(r)
        self.assertEqual(out["permissions"]["allow"], ["W2", "W3", "W4"])

    def test_security_lists_never_lose_an_item_the_kernel_removed(self):
        def kernel(d):
            d["permissions"]["deny"].remove("D1")
            d["permissions"]["ask"].remove("A1")
            d["sandbox"]["filesystem"]["denyWrite"].remove("P1")
            d["sandbox"]["filesystem"]["denyRead"].remove("R1")
            d["hooks"]["PreToolUse"].remove(self.GUARD)
        r, out = self.merge(self.nothing, kernel)
        self.assert_merged(r)
        self.assertIn("D1", out["permissions"]["deny"])
        self.assertIn("A1", out["permissions"]["ask"])
        self.assertIn("P1", out["sandbox"]["filesystem"]["denyWrite"])
        self.assertIn("R1", out["sandbox"]["filesystem"]["denyRead"])
        self.assertIn("python3 .claude/hooks/agent-guard.py", self.commands(out))
        self.assertIn("python3 .claude/hooks/fmt.py", self.commands(out))

    def test_kernel_additions_to_security_lists_and_hooks_come_after_owner_items(self):
        def owner(d):
            d["permissions"]["deny"].append("OWN_D")
            d["sandbox"]["filesystem"]["denyWrite"].append("OWN_P")

        def kernel(d):
            d["permissions"]["deny"].append("D3")
            d["permissions"]["ask"].append("A3")
            d["sandbox"]["filesystem"]["denyWrite"].append("P3")
            d["sandbox"]["filesystem"]["denyRead"].append("R3")
            d["hooks"]["PreToolUse"].append(self.NEWHOOK)
        r, out = self.merge(owner, kernel)
        self.assert_merged(r)
        self.assertEqual(out["permissions"]["deny"], ["D1", "D2", "OWN_D", "D3"])
        self.assertEqual(out["permissions"]["ask"], ["A1", "A2", "A3"])
        self.assertEqual(out["sandbox"]["filesystem"]["denyWrite"], ["P1", "P2", "OWN_P", "P3"])
        self.assertEqual(out["sandbox"]["filesystem"]["denyRead"], ["R1", "R2", "R3"])
        self.assertEqual(self.commands(out)[-1], "python3 .claude/hooks/new.py")

    def test_scalars_owner_wins_when_changed_else_kernel_and_a_double_change_is_reported(self):
        def owner(d):
            d["scalars"].update(delay_hours=72, s_owner="OWNVAL", s_same="SAME")

        def kernel(d):
            d["scalars"].update(delay_hours=24, s_kernel="KERNVAL", s_same="SAME")
        r, out = self.merge(owner, kernel)
        self.assert_merged(r)
        s = out["scalars"]
        self.assertEqual((s["delay_hours"], s["s_owner"], s["s_kernel"], s["s_same"]), (72, "OWNVAL", "KERNVAL", "SAME"))
        settled = json.dumps(r.get("settled"))
        for needle in ("delay_hours", "72", "24"):
            self.assertIn(needle, settled)
        for quiet in ("s_owner", "s_kernel", "s_same"):
            self.assertNotIn(quiet, settled)

    def test_kernel_only_scalar_change_is_not_reported(self):
        r, out = self.merge(self.nothing, lambda d: d["scalars"].update(delay_hours=24))
        self.assert_merged(r)
        self.assertEqual(out["scalars"]["delay_hours"], 24)
        self.assertFalse(r.get("settled"), r)

    def test_output_is_two_space_json_with_trailing_newline(self):
        r, _ = self.merge(lambda d: d.update(own_top=1), lambda d: d.update(kern_top=1))
        self.assert_merged(r)
        text = self.text(self.REL)
        self.assertTrue(text.endswith("}\n") and not text.endswith("\n\n"), repr(text[-5:]))
        self.assertTrue(text.startswith('{\n  "'), text[:12])
        self.assertNotIn("<<<<<<<", text)

    def test_other_json_files_keep_the_releases_own_indent(self):
        rel = ".brain/data.json"
        r, out = self.merge(lambda d: d.update(own_top=1), lambda d: d.update(kern_top=1), rel=rel, indent=4)
        self.assert_merged(r, rel)
        text = self.text(rel)
        self.assertTrue(text.startswith('{\n    "'), text[:12])
        self.assertTrue(text.endswith("}\n"))
        self.assertEqual((out["own_top"], out["kern_top"]), (1, 1))

    def test_unparseable_owner_json_is_a_conflict_as_today(self):
        base = self.base()
        self.release("1.0.0", {**self.v1, self.REL: self.dump(base)})
        self.install()
        (self.brain / self.REL).write_text("{not json\n", encoding="utf-8")
        self.commit_brain()
        base["zz_last"] = 1
        base["fa0"] = 9
        self.release("1.0.1", {**self.v1, self.REL: self.dump(base)})
        r = self.update()
        self.assertIn(self.REL, r["conflicts"], r)
        self.assertNotIn(self.REL, r["merged"], r)
        self.assertEqual(self.text(self.REL), "{not json\n")

    def test_unparseable_release_json_is_a_conflict_as_today(self):
        base = self.base()
        self.release("1.0.0", {**self.v1, self.REL: self.dump(base)})
        self.install()
        own = copy.deepcopy(base)
        own["zz_owner"] = 1
        (self.brain / self.REL).write_text(self.dump(own), encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, self.REL: '{\n  "zz_last": 0,\n  "zz_kernel": \n'})
        r = self.update()
        self.assertIn(self.REL, r["conflicts"], r)
        self.assertEqual(json.loads(self.text(self.REL)), own)

    def test_a_structural_merge_drops_the_held_row(self):
        """The file conflicts once (held at 1.0.0), then merges structurally: the lock holds it no more."""
        base = self.base()
        self.release("1.0.0", {**self.v1, self.REL: self.dump(base)})
        self.install()
        (self.brain / self.REL).write_text("{not json\n", encoding="utf-8")
        self.commit_brain()
        k1 = copy.deepcopy(base)
        k1["zz_last"] = 1
        self.release("1.0.1", {**self.v1, self.REL: self.dump(k1)})
        self.assertEqual(self.update(force=True)["conflicts"], [self.REL])
        self.assertEqual(self.lock()["held"], {self.REL: "1.0.0"})
        own = copy.deepcopy(base)
        own["zz_owner"] = 1
        (self.brain / self.REL).write_text(self.dump(own), encoding="utf-8")
        self.commit_brain("owner repairs the file")
        k2 = copy.deepcopy(base)
        k2["zz_kernel"] = 1
        self.kernel_text = self.dump(k2)
        self.release("1.0.2", {**self.v1, self.REL: self.kernel_text})
        r = self.update(force=True)
        self.assert_merged(r)
        out = json.loads(self.text(self.REL))
        self.assertEqual((out["zz_owner"], out["zz_kernel"]), (1, 1))


class AcceptanceConfigMergeTests(tpu.PangeaBase):
    """R2, `.brain/config.md`: only the fenced JSON block is merged; prose follows the release unless both edited it."""
    REL = ".brain/config.md"

    def conf(self):
        d = {"timezone": "Europe/Rome",
             "pangea": {"auto_update": True, "repo": str(self.repo), "delay_hours": 0}}
        d.update({f"f{i}": 0 for i in range(4)})
        d["zz_last"] = 0
        return d

    @staticmethod
    def doc(conf, prose="Prose v1.", trailer="Trailer v1."):
        return f"# Config\n\n{prose}\n\n```json brain-config\n{json.dumps(conf, indent=2)}\n```\n\n{trailer}\n"

    def setup_brain(self):
        base = self.doc(self.conf())
        self.release("1.0.0", {**self.v1, self.REL: base})
        self.install()
        (self.brain / self.REL).write_text(base, encoding="utf-8")  # the text the lock vouches for
        self.commit_brain("config as released")

    def block(self):
        m = tpu.pu.CONFIG_BLOCK_RE.search(self.text(self.REL))
        self.assertIsNotNone(m, self.text(self.REL))
        return json.loads(m.group(1))

    def test_json_block_merges_and_prose_follows_the_release(self):
        self.setup_brain()
        own = self.conf()
        own["pangea"]["delay_hours"] = 6
        own["own_key"] = 1
        own["zz_owner"] = 1
        (self.brain / self.REL).write_text(self.doc(own), encoding="utf-8")
        self.commit_brain()
        ker = self.conf()
        ker["kernel_key"] = 2
        ker["zz_kernel"] = 1
        kernel_text = self.doc(ker, prose="Prose v2.")
        self.release("1.0.1", {**self.v1, self.REL: kernel_text})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertIn(self.REL, r["merged"], r)
        self.assertNotIn(self.REL, r["conflicts"], r)
        out = self.block()
        self.assertEqual(out["pangea"]["delay_hours"], 6)
        self.assertEqual((out["own_key"], out["kernel_key"]), (1, 2))
        self.assertEqual(out["pangea"]["repo"], str(self.repo))
        self.assertIn("Prose v2.", self.text(self.REL))
        self.assertNotIn("Prose v1.", self.text(self.REL))
        self.assertEqual(self.lock()["files"][self.REL], tpu.sha(kernel_text.encode()))

    def test_prose_edited_on_both_sides_is_a_conflict_as_today(self):
        self.setup_brain()
        own = self.conf()
        own["zz_owner"] = 1
        mine = self.doc(own, prose="Prose mine.")
        (self.brain / self.REL).write_text(mine, encoding="utf-8")
        self.commit_brain()
        ker = self.conf()
        ker["zz_kernel"] = 1
        self.release("1.0.1", {**self.v1, self.REL: self.doc(ker, prose="Prose v2.")})
        r = self.update()
        self.assertIn(self.REL, r["conflicts"], r)
        self.assertNotIn(self.REL, r["merged"], r)
        self.assertEqual(self.text(self.REL), mine)


class AcceptanceReleaseFailureTests(tpu.PangeaBase):
    """R3 (a release's own failing test does not block), R4 (owner edits that break tests give way) and
    R5 (never stuck on one release)."""
    A_BASE = "".join(f"l{i} = {i}\n" for i in range(1, 11))
    A_OWNER = A_BASE.replace("l1 = 1\n", "l1 = 'OWNERBAD'\n")
    A_KERNEL_CLEAN = A_BASE.replace("l10 = 10\n", "l10 = 100\n")  # merges cleanly with the owner's line 1
    A_KERNEL_CONFLICT = A_BASE.replace("l1 = 1\n", "l1 = 'kernel'\n")  # same line as the owner's
    DOC_OWNER = tpu.DOC_V1.replace("line 5\n", "line 5 OWNERBAD\n")
    DOC_KERNEL = tpu.DOC_V1.replace("line 5\n", "line 5 (kernel)\n")
    PROBE = ("import unittest\nfrom pathlib import Path\n"
             "ROOT = Path(__file__).resolve().parents[3]\nRELS = RELS_LIST\n"
             "class OwnerProbe(unittest.TestCase):\n    def test_owner_probe(self):\n        for rel in RELS:\n"
             "            self.assertNotIn('OWNERBAD', (ROOT / rel).read_text(encoding='utf-8'), rel)\n")
    PROBE_REL = ".brain/evals/hooks/test_owner.py"
    OWN_FAIL_REL = ".brain/evals/hooks/test_rel.py"  # a test the release itself fails

    def probe(self, *rels):
        return self.PROBE.replace("RELS_LIST", repr(list(rels)))

    def owner_edit(self, rel, text):
        p = self.brain / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        self.commit_brain(f"owner edits {rel}")

    def connected(self, files):
        self.release("1.0.0", files)
        self.install()

    def head(self):
        return tpu.git(self.brain, "rev-parse", "HEAD")

    def locals_of(self, rel):
        p = self.brain / rel
        return sorted(x.name for x in p.parent.glob(p.name + ".local-*"))

    def all_locals(self):
        return sorted(str(x.relative_to(self.brain)) for x in self.brain.rglob("*.local-*") if ".git" not in x.parts)

    def break_with(self, rel, base, owner, kernel, probe_rels=None, extra=None):
        """A release that adds the probe test; the owner's file breaks it. Returns the update result."""
        files = {**self.v1, rel: base}
        self.connected(files)
        self.owner_edit(rel, owner)
        self.release("1.0.1", {**files, rel: kernel, self.PROBE_REL: self.probe(*(probe_rels or [rel])),
                               **(extra or {})})
        return self.update()

    def assert_gave_way(self, r, rel, owner_text, release_text):
        self.assertEqual(r["result"], "updated", r)
        self.assertIn(rel, r["replaced"], r)
        self.assertEqual(self.text(rel), release_text)
        self.assertEqual(self.lock()["files"][rel], tpu.sha(release_text.encode()))
        name = Path(rel).name
        copies = self.locals_of(rel)
        self.assertEqual(len(copies), 1, copies)
        self.assertRegex(copies[0], "^" + re.escape(name) + r"\.local-\d{8}$")
        self.assertEqual((self.brain / rel).with_name(copies[0]).read_text(encoding="utf-8"), owner_text)
        self.assertIn((Path(rel).parent / copies[0]).as_posix(),
                      tpu.git(self.brain, "ls-tree", "-r", "--name-only", "HEAD").split("\n"))
        self.assertEqual(tpu.git(self.brain, "status", "--porcelain"), "")

    def assert_stands(self, r, rel, owner_text, head):
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(self.text(rel), owner_text)
        self.assertEqual(self.all_locals(), [])
        self.assertEqual(self.head(), head)
        self.assertEqual(tpu.git(self.brain, "status", "--porcelain"), "")

    # R3 -----------------------------------------------------------------
    def test_a_test_the_release_itself_fails_does_not_block(self):
        self.connected(self.v1)
        self.release("1.0.1", {**self.v1, ".claude/skills/s/scripts/a.py": "x = 2\n", self.OWN_FAIL_REL: tpu.FAILING_TEST})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(self.text(".claude/skills/s/scripts/a.py"), "x = 2\n")
        self.assertEqual(self.lock()["version"], "1.0.1")
        self.assertTrue(any("test_bad" in str(x) for x in r["release_failures"]), r)
        body = tpu.git(self.brain, "log", "-1", "--format=%B").strip()
        self.assertIn("test_bad", body)
        self.assertEqual(tpu.git(self.brain, "status", "--porcelain"), "")

    def test_the_release_failure_list_does_not_name_tests_that_pass(self):
        self.connected(self.v1)
        self.release("1.0.1", {**self.v1, self.OWN_FAIL_REL: tpu.FAILING_TEST})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertNotIn("test_ok", json.dumps(r["release_failures"]))
        self.assertEqual(len(r["release_failures"]), 1, r)

    def test_a_release_failure_does_not_hide_a_markdown_failure_of_the_owner(self):
        files = {**self.v1, "doc.md": tpu.DOC_V1}
        self.connected(files)
        self.owner_edit("doc.md", self.DOC_OWNER)
        head = self.head()
        self.release("1.0.1", {**files, "doc.md": self.DOC_KERNEL, self.OWN_FAIL_REL: tpu.FAILING_TEST,
                               self.PROBE_REL: self.probe("doc.md")})
        r = self.update()
        self.assert_stands(r, "doc.md", self.DOC_OWNER, head)

    # R4 -----------------------------------------------------------------
    def test_merged_py_file_breaking_the_tests_gives_way_and_is_kept_beside(self):
        rel = ".claude/skills/s/scripts/a.py"
        r = self.break_with(rel, self.A_BASE, self.A_OWNER, self.A_KERNEL_CLEAN)
        self.assert_gave_way(r, rel, self.A_OWNER, self.A_KERNEL_CLEAN)

    def test_conflicting_py_file_breaking_the_tests_gives_way(self):
        rel = ".claude/skills/s/scripts/a.py"
        r = self.break_with(rel, self.A_BASE, self.A_OWNER, self.A_KERNEL_CONFLICT)
        self.assert_gave_way(r, rel, self.A_OWNER, self.A_KERNEL_CONFLICT)

    def test_sh_file_gives_way_like_py(self):
        rel = "tools/run.sh"
        base = "#!/bin/sh\n" + self.A_BASE
        owner = base.replace("l1 = 1\n", "l1 = OWNERBAD\n")
        kernel = base.replace("l10 = 10\n", "l10 = 100\n")
        r = self.break_with(rel, base, owner, kernel)
        self.assert_gave_way(r, rel, owner, kernel)

    def test_only_the_file_that_breaks_the_tests_is_replaced_needless_owner_edits_stay(self):
        rel, other = ".claude/skills/s/scripts/a.py", ".claude/skills/s/scripts/b.py"
        b_base = "".join(f"m{i} = {i}\n" for i in range(1, 11))
        b_owner = b_base.replace("m1 = 1\n", "m1 = 'fine'\n")
        b_kernel = b_base.replace("m10 = 10\n", "m10 = 100\n")
        files = {**self.v1, rel: self.A_BASE, other: b_base}
        self.connected(files)
        self.owner_edit(rel, self.A_OWNER)
        self.owner_edit(other, b_owner)
        self.release("1.0.1", {**files, rel: self.A_KERNEL_CLEAN, other: b_kernel,
                               self.PROBE_REL: self.probe(rel)})
        r = self.update()
        self.assert_gave_way(r, rel, self.A_OWNER, self.A_KERNEL_CLEAN)
        self.assertNotIn(other, r["replaced"], r)
        self.assertEqual(self.locals_of(other), [])
        self.assertIn("m1 = 'fine'", self.text(other))
        self.assertIn("m10 = 100", self.text(other))

    def precreate(self, rel, suffixes):
        """Older .local- copies for every date the run could be stamped with (the test's clock or the real one)."""
        days = {"20261105", dt.date.today().strftime("%Y%m%d")}
        made = {}
        for d in sorted(days):
            for s in suffixes:
                name = f"{Path(rel).name}.local-{d}{s}"
                (self.brain / rel).with_name(name).write_text(f"OLD {d}{s}\n", encoding="utf-8")
                made[name] = f"OLD {d}{s}\n"
        self.commit_brain("older local copies")
        return made

    def test_an_existing_local_copy_is_not_overwritten_the_new_one_gets_2(self):
        rel = ".claude/skills/s/scripts/a.py"
        files = {**self.v1, rel: self.A_BASE}
        self.connected(files)
        self.owner_edit(rel, self.A_OWNER)
        made = self.precreate(rel, [""])
        self.release("1.0.1", {**files, rel: self.A_KERNEL_CLEAN, self.PROBE_REL: self.probe(rel)})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        for name, text in made.items():
            self.assertEqual((self.brain / rel).with_name(name).read_text(encoding="utf-8"), text)
        fresh = [n for n in self.locals_of(rel) if n not in made]
        self.assertEqual(len(fresh), 1, fresh)
        self.assertRegex(fresh[0], r"^a\.py\.local-\d{8}-2$")
        self.assertEqual((self.brain / rel).with_name(fresh[0]).read_text(encoding="utf-8"), self.A_OWNER)

    def test_a_second_existing_copy_makes_the_new_one_get_3(self):
        rel = ".claude/skills/s/scripts/a.py"
        files = {**self.v1, rel: self.A_BASE}
        self.connected(files)
        self.owner_edit(rel, self.A_OWNER)
        made = self.precreate(rel, ["", "-2"])
        self.release("1.0.1", {**files, rel: self.A_KERNEL_CLEAN, self.PROBE_REL: self.probe(rel)})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        for name, text in made.items():
            self.assertEqual((self.brain / rel).with_name(name).read_text(encoding="utf-8"), text)
        fresh = [n for n in self.locals_of(rel) if n not in made]
        self.assertEqual(len(fresh), 1, fresh)
        self.assertRegex(fresh[0], r"^a\.py\.local-\d{8}-3$")
        self.assertEqual((self.brain / rel).with_name(fresh[0]).read_text(encoding="utf-8"), self.A_OWNER)

    def test_a_seed_is_never_replaced(self):
        rel = "journal/h.py"  # a seed in the stub installer
        base, owner, kernel = "h = 1\n", "h = 'OWNERBAD'\n", "h = 2\n"
        r = self.break_with(rel, base, owner, kernel)
        self.assertEqual(r["result"], "updated", r)  # seeds stand as in the brain in the pure run: the release's failure
        self.assertEqual(self.text(rel), owner)
        self.assertNotIn(rel, r.get("replaced") or [])
        self.assertEqual(self.all_locals(), [])

    def test_memory_wiki_and_raw_files_are_never_replaced(self):
        rels = ["memory/tool.py", "wiki/tool.py", "raw/tool.py"]
        files = {**self.v1, **{x: "t = 1\n" for x in rels}}
        self.connected(files)
        for x in rels:
            self.owner_edit(x, "t = 'OWNERBAD'\n")
        self.release("1.0.1", {**files, **{x: "t = 2\n" for x in rels}, self.PROBE_REL: self.probe(*rels)})
        r = self.update()
        for x in rels:
            self.assertEqual(self.text(x), "t = 'OWNERBAD'\n", x)
            self.assertNotIn(x, r.get("replaced") or [])
        self.assertEqual(self.all_locals(), [])

    def test_a_markdown_rule_the_owner_edited_keeps_the_owners_words_and_the_failure_stands(self):
        files = {**self.v1, "doc.md": tpu.DOC_V1}
        self.connected(files)
        self.owner_edit("doc.md", self.DOC_OWNER)
        head = self.head()
        self.release("1.0.1", {**files, "doc.md": self.DOC_KERNEL, self.PROBE_REL: self.probe("doc.md")})
        self.assert_stands(self.update(), "doc.md", self.DOC_OWNER, head)

    def test_a_settings_file_the_owner_edited_keeps_the_owners_value_and_the_failure_stands(self):
        rel = ".claude/settings.json"
        mk = lambda v, pad=0: json.dumps({"a": 1, "mode": v, "pad": pad}, indent=2) + "\n"  # noqa: E731
        files = {**self.v1, rel: mk("base")}
        self.connected(files)
        self.owner_edit(rel, mk("OWNERBAD"))
        head = self.head()
        self.release("1.0.1", {**files, rel: mk("kernel", 1), self.PROBE_REL: self.probe(rel)})
        self.assert_stands(self.update(), rel, mk("OWNERBAD"), head)

    def test_a_failure_that_replacing_code_does_not_cure_fails_with_nothing_written(self):
        rel = ".claude/skills/s/scripts/a.py"
        files = {**self.v1, rel: self.A_BASE, "doc.md": tpu.DOC_V1}
        self.connected(files)
        self.owner_edit(rel, self.A_OWNER)
        self.owner_edit("doc.md", self.DOC_OWNER)
        head = self.head()
        self.release("1.0.1", {**files, rel: self.A_KERNEL_CLEAN, "doc.md": self.DOC_KERNEL,
                               self.PROBE_REL: self.probe(rel, "doc.md")})
        self.assert_stands(self.update(), rel, self.A_OWNER, head)
        self.assertEqual(self.text("doc.md"), self.DOC_OWNER)
        self.assertEqual(self.lock()["version"], "1.0.0")

    def test_release_failure_and_owner_py_break_together_apply_and_list_only_the_release_failure(self):
        rel = ".claude/skills/s/scripts/a.py"
        r = self.break_with(rel, self.A_BASE, self.A_OWNER, self.A_KERNEL_CLEAN, extra={self.OWN_FAIL_REL: tpu.FAILING_TEST})
        self.assert_gave_way(r, rel, self.A_OWNER, self.A_KERNEL_CLEAN)
        listed = json.dumps(r["release_failures"])
        self.assertIn("test_bad", listed)
        self.assertNotIn("test_owner_probe", listed)

    # R5 -----------------------------------------------------------------
    def test_a_release_that_fails_to_apply_is_named_and_a_newer_one_is_still_tried(self):
        self.connected(self.v1)
        self.release("1.0.1", {**self.v1, ".claude/skills/s/scripts/a.py": "x = 2\n"}, broken=True)
        r = self.update(force=True)
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(r["to"], "1.0.1")
        self.assertIn("1.0.1", r["reason"])
        again = self.update(force=True)  # nothing newer: the same release is tried, not given up
        self.assertEqual((again["result"], again["to"]), ("failed", "1.0.1"), again)
        self.release("1.0.2", {**self.v1, ".claude/skills/s/scripts/a.py": "x = 3\n"})
        r = self.update(force=True)
        self.assertEqual((r["result"], r["to"]), ("updated", "1.0.2"), r)
        self.assertEqual(self.text(".claude/skills/s/scripts/a.py"), "x = 3\n")


if __name__ == "__main__":
    unittest.main()
