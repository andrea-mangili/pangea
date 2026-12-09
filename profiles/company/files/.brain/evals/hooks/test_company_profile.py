"""Tests for the company-profile hooks: patient-data guard and git sync.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -v

Synthetic data only: tax codes are generated here from invented name/date
parts and a computed check character; no literal code is stored in the file
(the guard would redact or block it). Git tests use a local bare repository;
no network.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
PY = sys.executable
HOOKS = SRC / ".claude" / "hooks"
sys.path.insert(0, str(HOOKS / "_lib"))

from patient_patterns import REDACTION, cf_check_char, find_cfs, is_valid_cf, redact_obj  # noqa: E402


def synthetic_cf(body: str = "ZZZQQQ" + "90" + "A" + "01" + "Z" + "999") -> str:
    """A synthetic code: invented letters, municipality code Z999 (not assigned)."""
    return body + cf_check_char(body)


def run_hook(script: str, event: dict, cwd: Path, env_root: Path):
    # Homebrew first, like a user PATH: macOS /usr/bin/git (xcrun shim) cannot write its
    # cache under a sandbox, so fetch would look "offline".
    env = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(env_root),
           "HOME": str(env_root)}
    p = subprocess.run([PY, str(env_root / ".claude/hooks" / script)], input=json.dumps(event),
                       capture_output=True, text=True, cwd=str(cwd), env=env, timeout=60)
    return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p.stderr


class Fixture:
    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="company fixture ✓ "))
        self.root = self.tmp / "Brain ü"
        self.root.mkdir()
        self.root = self.root.resolve()
        for rel in ("AGENTS.md", "CLAUDE.md", ".brain/config.md"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SRC / rel, self.root / rel)
        shutil.copytree(HOOKS, self.root / ".claude/hooks", ignore=shutil.ignore_patterns("__pycache__"))

    def set_config(self, **git_keys):
        p = self.root / ".brain/config.md"
        text = p.read_text(encoding="utf-8")
        start = text.index("```json brain-config\n") + len("```json brain-config\n")
        end = text.index("\n```", start)
        cfg = json.loads(text[start:end])
        cfg.setdefault("git", {}).update(git_keys)
        p.write_text(text[:start] + json.dumps(cfg, indent=2) + text[end:], encoding="utf-8")

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class PatternTests(unittest.TestCase):
    def test_valid_code_detected_and_redacted(self):
        cf = synthetic_cf()
        self.assertTrue(is_valid_cf(cf))
        self.assertEqual(find_cfs(f"paziente {cf}, referto"), [cf])
        self.assertEqual(find_cfs(f"lower {cf.lower()} too"), [cf.lower()])
        self.assertEqual(redact_obj({"a": [f"x {cf} y"]}), {"a": [f"x {REDACTION} y"]})

    def test_wrong_check_char_and_lookalikes_ignored(self):
        cf = synthetic_cf()
        wrong = cf[:15] + ("A" if cf[15] != "A" else "B")
        self.assertEqual(find_cfs(wrong), [])
        self.assertEqual(find_cfs("ABCDEFGHIJKLMNOP"), [])
        self.assertEqual(find_cfs("X" + cf), [])  # embedded in a longer token

    def test_omocodia_variant(self):
        body = "ZZZQQQ" + "9L" + "A" + "01" + "Z" + "9V9"
        cf = body + cf_check_char(body)
        self.assertEqual(find_cfs(cf), [cf])


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()
        self.cf = synthetic_cf()

    def tearDown(self):
        self.fx.close()

    def hook(self, event):
        return run_hook("patient-data-guard.py", event, self.fx.root, self.fx.root)

    def test_prompt_with_code_blocked(self):
        code, out, _ = self.hook({"hook_event_name": "UserPromptSubmit", "session_id": "s1",
                                  "prompt": f"analizza il referto di {self.cf}"})
        self.assertEqual(code, 0)
        self.assertEqual(out["decision"], "block")
        self.assertTrue(out["suppressOriginalPrompt"])
        self.assertNotIn(self.cf, json.dumps(out))
        logs = list((self.fx.root / ".brain/runtime.nosync/patient-guard").glob("*.jsonl"))
        self.assertEqual(len(logs), 1)
        self.assertNotIn(self.cf, logs[0].read_text(encoding="utf-8"))

    def test_clean_prompt_passes_silently(self):
        code, out, _ = self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "buongiorno"})
        self.assertEqual((code, out), (0, None))

    def test_write_with_code_denied(self):
        _, out, _ = self.hook({"hook_event_name": "PreToolUse", "tool_name": "Write",
                               "tool_input": {"file_path": str(self.fx.root / "wiki/x.md"),
                                              "content": f"caso: {self.cf}"}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_bash_with_code_denied(self):
        _, out, _ = self.hook({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                               "tool_input": {"command": f"grep {self.cf} ~/referti"}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_read_output_redacted_keeping_shape(self):
        resp = {"type": "text", "file": {"filePath": "/x/r.txt", "content": f"1\tNome\n2\t{self.cf}\n",
                                         "numLines": 2}}
        _, out, _ = self.hook({"hook_event_name": "PostToolUse", "tool_name": "Read",
                               "tool_input": {"file_path": "/x/r.txt"}, "tool_response": resp})
        new = out["hookSpecificOutput"]["updatedToolOutput"]
        self.assertEqual(set(new), set(resp))
        self.assertEqual(new["file"]["numLines"], 2)
        self.assertNotIn(self.cf, json.dumps(new))
        self.assertIn(REDACTION, new["file"]["content"])
        self.assertIn("systemMessage", out)

    def test_clean_output_untouched(self):
        _, out, _ = self.hook({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                               "tool_response": {"stdout": "ok", "stderr": ""}})
        self.assertIsNone(out)

    def test_stop_switch(self):
        p = self.fx.root / ".brain/config.md"
        text = p.read_text(encoding="utf-8")
        p.write_text(text.replace('"patient_guard": {\n    "enabled": true',
                                  '"patient_guard": {\n    "enabled": false'), encoding="utf-8")
        if '"enabled": false' not in p.read_text(encoding="utf-8"):
            self.skipTest("config has no patient_guard block")
        _, out, _ = self.hook({"hook_event_name": "UserPromptSubmit", "prompt": self.cf})
        self.assertIsNone(out)

    def test_guard_works_without_brain_root(self):
        tmp = Path(tempfile.mkdtemp(prefix="no brain "))
        try:
            shutil.copytree(HOOKS, tmp / ".claude/hooks", ignore=shutil.ignore_patterns("__pycache__"))
            _, out, _ = run_hook("patient-data-guard.py",
                                 {"hook_event_name": "UserPromptSubmit", "prompt": self.cf}, tmp, tmp)
            self.assertEqual(out["decision"], "block")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
    return r.stdout.strip()


class GitSyncTests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()
        self.fx.set_config(sync_on_start=True, push_remote="origin")
        root = self.fx.root
        self.bare = self.fx.tmp / "remote.git"
        git(self.fx.tmp, "init", "-q", "--bare", "-b", "main", str(self.bare))
        git(root, "init", "-q", "-b", "main")
        for k, v in (("user.name", "Test"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
            git(root, "config", k, v)
        (root / "a.md").write_text("a\n", encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        git(root, "remote", "add", "origin", str(self.bare))
        git(root, "push", "-q", "origin", "main")
        self.other = self.fx.tmp / "other clone"
        git(self.fx.tmp, "clone", "-q", str(self.bare), str(self.other))
        for k, v in (("user.name", "Other"), ("user.email", "o@example.invalid"), ("commit.gpgsign", "false")):
            git(self.other, "config", k, v)

    def tearDown(self):
        self.fx.close()

    def remote_commit(self, name="b.md"):
        (self.other / name).write_text("b\n", encoding="utf-8")
        git(self.other, "add", "-A")
        git(self.other, "commit", "-q", "-m", f"add {name}")
        git(self.other, "push", "-q", "origin", "main")

    def hook(self):
        return run_hook("git-sync.py", {"hook_event_name": "SessionStart", "source": "startup"},
                        self.fx.root, self.fx.root)

    def state(self, out):
        ctx = out["hookSpecificOutput"]["additionalContext"]
        return json.loads(ctx.split("remote sync: ", 1)[1])["state"]

    def test_up_to_date(self):
        _, out, _ = self.hook()
        self.assertEqual(self.state(out), "up-to-date")

    def test_behind_fast_forwards_and_is_idempotent(self):
        self.remote_commit()
        _, out, _ = self.hook()
        self.assertEqual(self.state(out), "fast-forwarded")
        self.assertTrue((self.fx.root / "b.md").is_file())
        _, out, _ = self.hook()
        self.assertEqual(self.state(out), "up-to-date")

    def test_diverged_is_reported_not_merged(self):
        self.remote_commit()
        (self.fx.root / "c.md").write_text("c\n", encoding="utf-8")
        git(self.fx.root, "add", "-A")
        git(self.fx.root, "commit", "-q", "-m", "local")
        head = git(self.fx.root, "rev-parse", "HEAD")
        _, out, _ = self.hook()
        self.assertEqual(self.state(out), "diverged")
        self.assertEqual(git(self.fx.root, "rev-parse", "HEAD"), head)

    def test_check_mode_does_not_merge(self):
        self.fx.set_config(sync_on_start="check")
        self.remote_commit()
        head = git(self.fx.root, "rev-parse", "HEAD")
        _, out, _ = self.hook()
        self.assertEqual(self.state(out), "behind-check-only")
        self.assertEqual(git(self.fx.root, "rev-parse", "HEAD"), head)

    def test_off_is_silent(self):
        self.fx.set_config(sync_on_start=False)
        self.remote_commit()
        _, out, _ = self.hook()
        self.assertIsNone(out)

    def test_offline_reported(self):
        git(self.fx.root, "remote", "set-url", "origin", str(self.fx.tmp / "missing.git"))
        _, out, _ = self.hook()
        self.assertEqual(self.state(out), "offline")
        self.assertIn("systemMessage", out)


if __name__ == "__main__":
    unittest.main()
