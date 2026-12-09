"""Tests for .claude/hooks/agent-guard.py (R6, migration 0014).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -v

A fixture brain (with a golden folder) and a scratch install are built under
the temp folder; the guard is driven through subprocesses with synthetic
PreToolUse JSON. Allowed calls print nothing; denied calls print a deny
decision. No network, no real data, no Claude Code process.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
PY = sys.executable
GUARD_REL = ".claude/hooks/agent-guard.py"
# A brain outside the temp roots (the fixture and, in a scratch install, SRC are inside them).
OUTSIDE = Path.home() / "agent-guard-probe-nonexistent"


class GuardFixture:
    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agent guard ✓ ")).resolve()
        self.root = self.tmp / "brain"
        (self.root / ".brain").mkdir(parents=True)
        shutil.copy2(SRC / "AGENTS.md", self.root / "AGENTS.md")
        from test_hooks import kernel_config  # a migrated brain's own runtime folder (personal-brain trial 0.3.57)
        (self.root / ".brain/config.md").write_text(
            kernel_config((SRC / ".brain/config.md").read_text(encoding="utf-8")), encoding="utf-8")
        shutil.copytree(SRC / ".claude/hooks", self.root / ".claude/hooks",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for rel in (".brain/evals/golden/website.md", ".brain/evals/fixtures/website/brief.md",
                    ".claude/skills/deep-study/scripts/research_fetch.py", "wiki/index.md"):
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("synthetic\n", encoding="utf-8")
        self.scratch = self.tmp / "scratch install"
        for rel in (".claude/skills/website/SKILL.md",
                    ".claude/skills/source-watch/scripts/watch_check.py",
                    ".claude/skills/daily-journal/scripts/brain_push.py",
                    ".brain/evals/golden/website.md"):
            p = self.scratch / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("synthetic\n", encoding="utf-8")

    def run(self, agent, tool, tool_input):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root))
        event = {"hook_event_name": "PreToolUse", "tool_name": tool,
                 "tool_input": tool_input, "cwd": str(self.root)}
        args = agent if isinstance(agent, list) else [agent] if agent else []
        r = subprocess.run([PY, "-B", str(self.root / GUARD_REL)] + args,
                           input=json.dumps(event), capture_output=True, text=True, env=env,
                           timeout=30)
        self_out = r.stdout.strip()
        if r.returncode != 0:
            raise AssertionError(f"guard exit {r.returncode}: {r.stderr}")
        if not self_out:
            return None
        out = json.loads(self_out)["hookSpecificOutput"]
        assert out["permissionDecision"] == "deny", out
        return out["permissionDecisionReason"]

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class AgentGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def allow(self, *a):
        self.assertIsNone(self.f.run(*a))

    def deny(self, *a, contains=None):
        reason = self.f.run(*a)
        self.assertIsNotNone(reason, f"expected deny for {a}")
        self.assertIn("[brain:agent-guard:", reason)
        if contains:
            self.assertIn(contains, reason)

    # researcher / source-verifier -------------------------------------------------
    def test_research_bash_allowed_forms(self):
        rf = ".claude/skills/deep-study/scripts/research_fetch.py"
        for agent in ("researcher", "source-verifier"):
            self.allow(agent, "Bash", {"command": f"python3 {rf} scrape --provider firecrawl --max-chars 12000 https://code.claude.com/docs/en/sub-agents"})
            self.allow(agent, "Bash", {"command": f'python3 {rf} search --provider exa -n 5 "custom subagent tools"'})
            self.allow(agent, "Bash", {"command": f'python3 -B "{self.f.root}/{rf}" scrape --find "omit Agent from" https://example.org'})

    def test_research_bash_denied_forms(self):
        rf = ".claude/skills/deep-study/scripts/research_fetch.py"
        for cmd in (f"python3 {rf} init-env", f"python3 {rf}",
                    f"python3 {rf} scrape https://example.org | head -5",
                    f"cd /tmp && python3 {rf} scrape https://example.org",
                    f"python3 {rf} scrape $URL", "cat .env",
                    "python3 .claude/skills/llm-wiki/scripts/fetch_source.py --url https://example.org",
                    f"python3 {rf} scrape https://example.org\nrm x"):
            self.deny("researcher", "Bash", {"command": cmd})

    def test_research_read_only_search_commands(self):
        # learn-056: no Grep/Glob tools in this harness build; grep/find/ls stand in.
        for agent in ("researcher", "source-verifier"):
            for cmd in ("ls", "ls -la /private/tmp/claude-501/gb/docs",
                        "grep -rn -e 'Never edit a timeline' /private/tmp/claude-501/gb/docs",
                        "grep -c subagent wiki/index.md",
                        "find /private/tmp/claude-501/gb/skills -name SKILL.md -maxdepth 2"):
                self.allow(agent, "Bash", {"command": cmd})
        for cmd in ("find . -name '*.md' -exec rm {} +", "find . -delete",
                    "find . -fprint out.txt", "grep -r x . | head", "grep x .env",
                    "ls > out.txt", "grep -rn x $HOME", "find . -name x -ok rm {} ;",
                    "grep x file\nrm y"):
            self.deny("researcher", "Bash", {"command": cmd})
        self.deny("golden-runner", "Bash", {"command": "grep -r x ."})

    def test_research_reads_and_tools(self):
        self.allow("researcher", "Read", {"file_path": str(self.f.root / "wiki/index.md")})
        self.allow("researcher", "Grep", {"pattern": "subagent", "path": "wiki"})
        self.allow("researcher", "Grep", {"pattern": "subagent"})
        self.deny("researcher", "Read", {"file_path": str(self.f.root / ".env")}, contains="secret")
        self.allow("researcher", "WebSearch", {"query": "x"})
        self.allow("researcher", "ToolSearch", {"query": "select:WebFetch"})
        for agent in ("researcher", "source-verifier", "golden-runner"):
            self.allow(agent, "SubagentHandback", {"report": "x"})
        self.deny("source-verifier", "WebSearch", {"query": "x"})
        for tool in ("Write", "Edit", "Agent", "NotebookEdit"):
            self.deny("researcher", tool, {"file_path": str(self.f.root / "wiki/x.md")})

    # golden-runner -----------------------------------------------------------------
    def test_golden_runner_blind(self):
        for p in (self.f.root / ".brain/evals/golden/website.md",
                  self.f.scratch / ".brain/evals/golden/website.md"):
            self.deny("golden-runner", "Read", {"file_path": str(p)}, contains="golden")
        self.deny("golden-runner", "Grep", {"pattern": "expected", "path": str(self.f.scratch)}, contains="golden")
        self.deny("golden-runner", "Glob", {"pattern": "*", "path": str(self.f.scratch / ".brain/evals")})
        self.deny("golden-runner", "Glob", {"pattern": "**/golden/*", "path": str(self.f.scratch / ".claude")})
        self.deny("golden-runner", "Grep", {"pattern": "x"}, contains="explicit")

    def test_golden_runner_allowed_reads(self):
        self.allow("golden-runner", "Read", {"file_path": str(self.f.scratch / ".claude/skills/website/SKILL.md")})
        self.allow("golden-runner", "Read", {"file_path": str(self.f.root / ".brain/evals/fixtures/website/brief.md")})
        self.allow("golden-runner", "Grep", {"pattern": "step", "path": str(self.f.scratch / ".claude/skills")})
        self.allow("golden-runner", "Glob", {"pattern": "**/*.md", "path": str(self.f.root / ".brain/evals/fixtures")})

    def test_golden_runner_outside_scope(self):
        self.deny("golden-runner", "Read", {"file_path": str(OUTSIDE / "wiki/index.md")}, contains="reads only")
        self.deny("golden-runner", "Read", {"file_path": str(OUTSIDE / "memory/working.md")})
        self.deny("golden-runner", "Glob", {"pattern": "../*", "path": str(self.f.scratch / ".claude")})
        for tool in ("Write", "Edit", "WebFetch"):
            self.deny("golden-runner", tool, {"file_path": str(self.f.scratch / "x.md")})

    def test_golden_runner_bash(self):
        wc = self.f.scratch / ".claude/skills/source-watch/scripts/watch_check.py"
        self.allow("golden-runner", "Bash", {"command": f'python3 "{wc}" --root "{self.f.scratch}" --dry-run'})
        push = self.f.scratch / ".claude/skills/daily-journal/scripts/brain_push.py"
        self.deny("golden-runner", "Bash", {"command": f'python3 "{push}" run'}, contains="brain_push")
        self.deny("golden-runner", "Bash", {"command": f'python3 "{wc}" --file "{self.f.scratch}/.brain/evals/golden/website.md"'}, contains="golden")
        self.deny("golden-runner", "Bash", {"command": f'python3 "$TMPDIR/scratch/.claude/skills/x/scripts/y.py"'})
        self.deny("golden-runner", "Bash", {"command": f"python3 {OUTSIDE}/.claude/skills/brain-lint/scripts/brain_lint.py"}, contains="scratch")
        self.deny("golden-runner", "Bash", {"command": f'python3 "{self.f.scratch}/.claude/skills/website/SKILL.py"'})
        self.deny("golden-runner", "Bash", {"command": f'cat "{self.f.scratch}/.claude/skills/website/SKILL.md"'})

    # code-reviewer ---------------------------------------------------------------
    CODEX = str(Path.home() / ".claude/plugins/cache/openai-codex/codex/9.9.9/scripts/codex-companion.mjs")

    def review_repo(self, files):
        repo = self.f.tmp / f"repo {len(list(self.f.tmp.glob('repo *')))}"
        repo.mkdir()
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(git[:3] + ["init", "-q", "-b", "main"], check=True)
        (repo / "base.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(git + ["add", "base.py"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "base"], check=True)
        for rel in files:
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("synthetic\n", encoding="utf-8")
        return repo

    def box(self):
        return str(self.f.root / ".claude/hooks/tools/codex_box.py")

    def codex(self, repo, args, script=None, flags=""):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.f.root))
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                 "tool_input": {"command": f'python3 {flags}"{script or self.box()}" {args}'}, "cwd": str(repo)}
        r = subprocess.run([PY, "-B", str(self.f.root / GUARD_REL), "code-reviewer"],
                           input=json.dumps(event), capture_output=True, text=True, env=env, timeout=30)
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if r.stdout.strip() else None

    def test_code_reviewer_read_only_bash(self):
        for cmd in ("git status --short", "git diff --stat", "git log --oneline -5",
                    "git show HEAD --stat", "git diff main...HEAD -- src/a.py", "grep -rn TODO .claude",
                    "ls -la"):
            self.allow("code-reviewer", "Bash", {"command": cmd})
        for cmd in ("git commit -m x", "git push", "git -C /tmp status", "git -c core.pager=x log",
                    "git diff --output=out.txt", "git diff --ext-diff", "git show HEAD:.env",
                    "git diff | head", "rm -rf x", "python3 x.py", "codex review",
                    "node /tmp/codex-companion.mjs review --wait --scope working-tree",
                    f'node "{self.CODEX}" task --wait fix it', f'node "{self.CODEX}" transfer',
                    f'node "{self.CODEX}" setup --enable-review-gate',
                    f'node "{self.CODEX}" review --background --scope working-tree',
                    f'node "{self.CODEX}" review --scope working-tree',
                    f'node "{self.CODEX}" review --wait',
                    f'node "{self.CODEX}" review --wait --scope working-tree',
                    f'node "{self.CODEX}" adversarial-review --wait --base main'):
            self.deny("code-reviewer", "Bash", {"command": cmd})
        for tool in ("Write", "Edit", "Agent", "WebFetch", "WebSearch"):
            self.deny("code-reviewer", tool, {"file_path": str(self.f.root / "x.py")})
        self.allow("code-reviewer", "Read", {"file_path": str(self.f.root / "wiki/index.md")})
        self.deny("code-reviewer", "Read", {"file_path": str(self.f.root / ".env")}, contains="secret")

    def test_code_reviewer_codex_privacy(self):
        code = self.review_repo([".claude/hooks/x.py", ".claude/skills/s/SKILL.md", "tests/t.mjs"])
        self.assertIsNone(self.codex(code, "review --scope working-tree"))
        self.assertIsNone(self.codex(code, "review --scope working-tree --focus retries"))
        self.assertIsNone(self.codex(code, "review --scope working-tree", flags="-B "))
        for bad in ("review", "review --scope working-tree --repo /tmp", "review --base",
                    "stage --scope working-tree", "review --scope everything"):
            self.assertIsNotNone(self.codex(code, bad), bad)
        other = self.f.tmp / "codex_box.py"
        other.write_text("x = 1\n", encoding="utf-8")
        self.assertIn("codex_box.py", self.codex(code, "review --scope working-tree", script=str(other)))
        for private in ("journal/2026/10/2026-10-18.md", "memory/working.md", "raw/x.py",
                        "wiki/topic/page.md", ".brain/scope.md", "thesis/ch1.tex"):
            repo = self.review_repo(["src/ok.py", private])
            reason = self.codex(repo, "review --scope working-tree")
            self.assertIsNotNone(reason, private)
            self.assertIn(private, reason)
        clean = self.review_repo([])
        self.assertIn("nothing to review", self.codex(clean, "review --scope working-tree"))
        self.assertIn("git failed", self.codex(clean, "review --base no-such-ref"))
        not_git = self.f.tmp / "not git"
        not_git.mkdir(exist_ok=True)
        self.assertIn("git failed", self.codex(not_git, "review --scope working-tree"))

    def test_code_reviewer_codex_attack_only_on_a_decision_brief(self):
        """Plan item 39: Codex may attack one small decision brief under projects/<id>/decisions/."""
        rel = "projects/p/decisions/2026-11-26-x.md"
        p = self.f.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# Decision\nWe keep one kernel.\n", encoding="utf-8")
        self.assertIsNone(self.codex(self.f.root, f"attack --brief {rel}"))
        for bad, why in ((f"attack --brief {rel} --focus x", "exactly --brief"),
                         ("attack", "exactly --brief"),
                         ("attack --brief journal/2026/11/2026-11-26.md", "decisions/"),
                         ("attack --brief projects/p/decisions/../../memory/working.md", "decisions/"),
                         ("attack --brief projects/p/decisions/none.md", "missing"),
                         (f"attack --brief /{rel}", "decisions/")):
            reason = self.codex(self.f.root, bad)
            self.assertIsNotNone(reason, bad)
            self.assertIn(why, reason, bad)
        big = p.with_name("big.md")
        big.write_text("x" * 17000, encoding="utf-8")
        self.assertIn("bytes", self.codex(self.f.root, "attack --brief projects/p/decisions/big.md"))
        secret = p.with_name("secret.md")
        secret.write_text("token " + "ghp_" + "a" * 36 + "\n", encoding="utf-8")
        self.assertIn("secret", self.codex(self.f.root, "attack --brief projects/p/decisions/secret.md"))
        link = p.with_name("link.md")
        link.symlink_to(p)
        self.assertIn("symlink", self.codex(self.f.root, "attack --brief projects/p/decisions/link.md"))
        # a symlinked parent folder (code-reviewer finding 1): memory/ must not pass as decisions/
        (self.f.root / "memory").mkdir(exist_ok=True)
        (self.f.root / "memory/note.md").write_text("PRIVATE\n", encoding="utf-8")
        (self.f.root / "projects/q").mkdir(parents=True, exist_ok=True)
        (self.f.root / "projects/q/decisions").symlink_to(self.f.root / "memory")
        self.assertIn("symlink", self.codex(self.f.root, "attack --brief projects/q/decisions/note.md"))
        # ".." or "." as the project id matches the name pattern; the part check stops it
        for rel in ("projects/../decisions/x.md", "projects/./decisions/x.md"):
            self.assertIn("decisions/", self.codex(self.f.root, f"attack --brief {rel}"), rel)

    # fail closed --------------------------------------------------------------------
    def test_unknown_agent_and_bad_input(self):
        self.deny("stranger", "Read", {"file_path": "x"}, contains="no guard policy")
        self.deny(None, "Read", {"file_path": "x"})
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.f.root))
        r = subprocess.run([PY, "-B", str(self.f.root / GUARD_REL), "researcher"], input="not json",
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")


class AgentMemoryTests(unittest.TestCase):
    """Native agent memory (migration 0041, personal-brain ob-008): own directory only,
    content and size checks, agents without `memory:` kept out, lint."""

    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        agents = cls.f.root / ".claude/agents"
        agents.mkdir(parents=True)
        for name, mem in (("researcher", "memory: project\n"), ("code-reviewer", "memory: project\n"),
                          ("golden-runner", "")):
            (agents / f"{name}.md").write_text(f"---\nname: {name}\nmodel: sonnet\n{mem}---\n\nbody\n",
                                               encoding="utf-8")
        cls.mem = cls.f.root / ".claude/agent-memory"

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def path(self, agent, name="MEMORY.md"):
        return str(self.mem / agent / name)

    def test_own_memory_read_write_edit(self):
        self.assertIsNone(self.f.run("researcher", "Write",
                                     {"file_path": self.path("researcher"), "content": "- [x](x.md) lesson\n"}))
        p = Path(self.path("researcher"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("- old lesson\n", encoding="utf-8")
        self.assertIsNone(self.f.run("researcher", "Edit", {"file_path": str(p), "old_string": "old",
                                                             "new_string": "new"}))
        self.assertIsNone(self.f.run("researcher", "Read", {"file_path": str(p)}))
        self.assertIsNone(self.f.run("researcher", "Glob", {"path": str(p.parent), "pattern": "*.md"}))
        # relative path from the brain root
        self.assertIsNone(self.f.run("code-reviewer", "Write", {"file_path": ".claude/agent-memory/code-reviewer/a.md",
                                                                "content": "lesson\n"}))

    def test_other_agent_and_agent_without_memory_denied(self):
        r = self.f.run("researcher", "Read", {"file_path": self.path("code-reviewer")})
        self.assertIn("only your own memory directory", r)
        r = self.f.run("golden-runner", "Write", {"file_path": self.path("golden-runner"), "content": "x\n"})
        self.assertIn("has no agent memory", r)
        r = self.f.run("golden-runner", "Read", {"file_path": self.path("researcher")})
        self.assertIn("has no agent memory", r)

    def test_content_and_size_refused(self):
        for text, why in (("ask someone@example.org\n", "e-mail"), ("call +39 333 1234567\n", "phone"),
                          ("key sk-ant-" + "a" * 30 + "\n", "secret"),
                          ("x\n" * 201, "MEMORY.md over"), ("y" * 25_001, "over 25000 bytes")):
            r = self.f.run("researcher", "Write", {"file_path": self.path("researcher"), "content": text})
            self.assertIsNotNone(r, why)
            self.assertIn(why, r)
        r = self.f.run("researcher", "Write", {"file_path": self.path("researcher", "notes.txt"), "content": "x"})
        self.assertIn(".md files", r)
        # an Edit is judged on the whole resulting file
        p = Path(self.path("researcher", "topic.md"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("contact: someone@\n", encoding="utf-8")
        r = self.f.run("researcher", "Edit", {"file_path": str(p), "old_string": "@", "new_string": "@example.org"})
        self.assertIn("e-mail", r)
        # dates and scores are not phone numbers
        self.assertIsNone(self.f.run("researcher", "Write", {"file_path": str(p), "content": "2026-10-30: 3/5\n"}))

    def test_memory_only_guard_of_an_own_agent(self):
        """0.3.60: the migration gives an own memory agent Write/Edit and this guard; writes stay in its memory,
        every other tool passes as before; an unknown agent without the flag is still denied."""
        (self.f.root / ".claude/agents/own-reader.md").write_text(
            "---\nname: own-reader\ntools: Read, Write, Edit\nmemory: project\n---\n\nbody\n", encoding="utf-8")
        own = ["own-reader", "--memory-only"]
        self.assertIsNone(self.f.run(own, "Write", {"file_path": self.path("own-reader"), "content": "- lesson\n"}))
        self.assertIsNone(self.f.run(own, "Read", {"file_path": str(self.f.root / "wiki/index.md")}))
        self.assertIsNone(self.f.run(own, "WebFetch", {"url": "https://example.org"}))
        for tool, ti in (("Write", {"file_path": str(self.f.root / "wiki/index.md"), "content": "x"}),
                         ("Edit", {"file_path": str(self.f.root / "wiki/index.md"), "old_string": "s",
                                   "new_string": "t"}),
                         ("NotebookEdit", {"notebook_path": str(self.f.root / "n.ipynb"), "new_source": "x"}),
                         ("Bash", {"command": "ls"})):
            with self.subTest(tool=tool):
                self.assertIn("only in your own agent memory", self.f.run(own, tool, ti))
        r = self.f.run(own, "Write", {"file_path": self.path("researcher"), "content": "x\n"})
        self.assertIn("only your own memory directory", r)
        self.assertIn("no guard policy", self.f.run("own-reader", "Read", {"file_path": str(self.f.root / "wiki/index.md")}))
        self.assertIn("no guard policy", self.f.run(["own-reader", "--memory-only", "x"], "Read",
                                                    {"file_path": str(self.f.root / "wiki/index.md")}))

    def test_memory_only_edge_cases(self):
        """mutation-tester 2026-11-09: MultiEdit, read-only tools, malformed flag forms, built-in policies."""
        (self.f.root / ".claude/agents/own-reader.md").write_text(
            "---\nname: own-reader\ntools: Read, Write, Edit\nmemory: project\n---\n\nbody\n", encoding="utf-8")
        own = ["own-reader", "--memory-only"]
        outside = str(self.f.root / "wiki/index.md")
        r = self.f.run(own, "MultiEdit", {"file_path": outside, "edits": [{"old_string": "s", "new_string": "t"}]})
        self.assertIn("only in your own agent memory", r)
        for tool, ti in (("Grep", {"pattern": "x", "path": str(self.f.root)}), ("Glob", {"pattern": "*.md"}),
                         ("WebSearch", {"query": "x"})):
            with self.subTest(tool=tool):
                self.assertIsNone(self.f.run(own, tool, ti))
        for agent in (["?", "--memory-only"], ["", "--memory-only"], ["--memory-only"], ["own-reader"],
                      ["own-reader", "--memory-only", "--memory-only"], ["own-reader", "memory-only"]):
            with self.subTest(agent=agent):
                self.assertIn("no guard policy", self.f.run(agent, "Read", {"file_path": outside}))
        r = self.f.run(["researcher", "--memory-only"], "Write", {"file_path": outside, "content": "x"})
        self.assertIn("not in this agent's policy", r)

    def test_tools_outside_memory_still_follow_the_policy(self):
        r = self.f.run("researcher", "Write", {"file_path": str(self.f.root / "wiki/index.md"), "content": "x"})
        self.assertIn("not in this agent's policy", r)

    def test_lint(self):
        sys.path.insert(0, str(self.f.root / ".claude/hooks/_lib"))
        try:
            import agent_memory as am
        finally:
            sys.path.pop(0)
        for d in ("researcher", "golden-runner", "stranger"):
            (self.mem / d).mkdir(parents=True, exist_ok=True)
        (self.mem / "researcher" / "MEMORY.md").write_text("- lesson\n", encoding="utf-8")
        (self.mem / "researcher" / "bad.md").write_text("mail a@b.org\n", encoding="utf-8")
        (self.mem / "researcher" / "x.json").write_text("{}", encoding="utf-8")
        errors = "\n".join(am.lint(self.f.root)["errors"])
        self.assertIn("researcher/bad.md: an e-mail address", errors)
        self.assertIn("researcher/x.json: not a .md file", errors)
        self.assertIn("golden-runner: the agent's definition sets no `memory:`", errors)
        self.assertIn("stranger: no agent of that name", errors)
        self.assertNotIn("MEMORY.md", errors)


if __name__ == "__main__":
    unittest.main()
