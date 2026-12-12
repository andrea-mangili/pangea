"""Acceptance tests for Pangea 0.3.70 R1: the night job is on by default (task self-maintenance-on-0370).

Requirement: projects/brain-system/init-prompt-v0/proposals/self-maintenance-on-0370-requirement.md § R1.
Written before the code, from the requirement only. Synthetic temp brains, a stub `claude`, no network.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_night_default_0370.py -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_journal_auto as tja  # noqa: E402
import test_night_consolidate as tnc  # noqa: E402


class AcceptanceNightDefaultTests(tnc.NightCase):
    """R1.1 to R1.3 through night_consolidate.py (`status` and `run`)."""

    SUNDAY = "2026-11-22T03:30:00+01:00"  # the weekly pass runs on Sundays (weekly_day 6)
    NO_MODE_SHAPES = (None, {}, {"prompt_audit": False}, {"model": "sonnet"}, {"max_budget_usd": 0.5})

    def status(self):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "BRAIN_UNATTENDED")}
        p = subprocess.run([tnc.PY, str(self.b.root / tnc.SCRIPT_REL), "status", "--root", str(self.b.root)],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def config_bytes(self):
        return (self.b.root / ".brain" / "config.md").read_bytes()

    def one_session(self):
        self.add_session("s1", prompts=["please ingest the anthropic memory page", "again"], skills=["llm-wiki"])
        self.set_ops([self.good_op()])

    def audit_calls(self):
        return [c for c in self.calls() if any("/doctor prompt-audit" in a for a in c["args"])]

    def assert_shadow_run(self):
        self.one_session()
        rc, out, err = self.run_job()
        self.assertEqual(rc, 0, err)
        self.assertNotEqual(out["result"], "off")
        self.assertEqual(out["result"], "shadow")
        self.assertEqual(out["accepted"], 1)
        self.assertTrue((self.night_dir() / "shadow-2026-11-17.md").is_file())

    def weekly_run(self, night):
        self.set_night(night)
        self.one_session()
        rc, out, err = self.run_job(now=self.SUNDAY)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["result"], "shadow", out)
        self.assertTrue(out["weekly"], out)
        return out

    def test_status_reports_shadow_when_night_has_no_mode(self):
        """Breaks if DEFAULTS["mode"] stays "off", or `status` reports the raw config instead of the effective mode."""
        for shape in self.NO_MODE_SHAPES:
            with self.subTest(night=shape):
                self.set_night(shape)
                self.assertEqual(self.status()["mode"], "shadow")

    def test_status_keeps_an_explicit_mode(self):
        """existing. Breaks if the new default overrides a mode the owner wrote (off, shadow or live)."""
        for mode in ("off", "shadow", "live"):
            with self.subTest(mode=mode):
                self.set_night({"mode": mode})
                self.assertEqual(self.status()["mode"], mode)

    def test_run_without_a_night_key_does_a_shadow_run(self):
        """Breaks if `run` still returns {"result": "off"} when the config has no `night` key."""
        self.set_night(None)
        self.assert_shadow_run()

    def test_run_with_a_night_object_without_mode_does_a_shadow_run(self):
        """Breaks if the default is applied only when the whole `night` object is absent."""
        self.set_night({"prompt_audit": False})
        self.assert_shadow_run()

    def test_prompt_audit_defaults_to_true_without_a_night_key(self):
        """Breaks if DEFAULTS["prompt_audit"] stays False: the weekly pass makes no /doctor prompt-audit call."""
        out = self.weekly_run(None)
        self.assertEqual(len(self.audit_calls()), 1)
        self.assertIn("prompt_audit", out)

    def test_prompt_audit_defaults_to_true_when_only_the_mode_is_set(self):
        """Breaks if prompt_audit is true by default only for a brain with no night object at all."""
        self.weekly_run({"mode": "shadow"})
        self.assertEqual(len(self.audit_calls()), 1)

    def test_explicit_prompt_audit_false_is_kept(self):
        """existing. Breaks if the default overrides an explicit `prompt_audit: false`."""
        self.weekly_run({"mode": "shadow", "prompt_audit": False})
        self.assertEqual(self.audit_calls(), [])

    def test_explicit_off_stays_off_and_the_config_is_never_rewritten(self):
        """existing. Breaks if any run path (run, forced run, catch-up) turns an explicit off into another
        value, or if `run` does anything but report off."""
        self.set_night({"mode": "off"})
        self.one_session()
        before = self.config_bytes()
        rc, out, err = self.run_job()
        self.assertEqual((rc, out["result"]), (0, "off"), err)
        rc, out, err = self.run_job("--force")
        self.assertEqual((rc, out["result"]), (0, "off"), err)
        self.run_job("--catch-up")  # a quiet result prints nothing
        self.assertEqual(self.calls(), [], "no worker, no probe while off")
        self.assertEqual(self.config_bytes(), before)
        self.assertEqual(self.status()["mode"], "off")
        self.assertEqual(self.config_bytes(), before)


class AcceptanceNightHookTests(unittest.TestCase):
    """R1.3 (hook side) and R1.4: journal-auto.py starts `night_consolidate.py run --catch-up`."""

    NOW = "2026-09-26T08:15:00+02:00"

    def setUp(self):
        self.b = tja.AutoBrain()
        self.addCleanup(self.b.cleanup)
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in ("BRAIN_UNATTENDED", "CLAUDE_CODE_REMOTE"):
            os.environ.pop(key, None)

    def night(self, night):
        """Set the config's `night` value (None removes the key) and install a stand-in that records its arguments."""
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        start = t.index("\n", t.index("```json")) + 1
        end = t.index("```", start)
        cfg = json.loads(t[start:end])
        if night is None:
            cfg.pop("night", None)
        else:
            cfg["night"] = night
        c.write_text(t[:start] + json.dumps(cfg, indent=2) + "\n" + t[end:], encoding="utf-8")
        marker = self.b.root / "night-called.txt"
        stub = self.b.root / ".claude/skills/brain-memory/scripts/night_consolidate.py"
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text("import sys\nfrom pathlib import Path\n"
                        f"Path({str(marker)!r}).write_text(' '.join(sys.argv[1:]))\n", encoding="utf-8")
        marker.unlink(missing_ok=True)
        return marker

    def start(self, source="startup"):
        return self.b.hook("journal-auto.py", {"session_id": "sess-A", "hook_event_name": "SessionStart",
                                               "source": source, "cwd": str(self.b.root)}, self.NOW)

    def started(self, marker, tries=30):
        for _ in range(tries):
            if marker.exists():
                return True
            time.sleep(0.1)
        return False

    def test_absent_night_key_starts_the_catch_up(self):
        """Breaks if start_night_catchup treats a missing `night` key (mode None) as off."""
        marker = self.night(None)
        self.start()
        self.assertTrue(self.started(marker))
        self.assertEqual(marker.read_text(), "run --catch-up")

    def test_night_object_without_mode_starts_the_catch_up(self):
        """Breaks if only an absent `night` object, not an absent `mode`, counts as the default."""
        marker = self.night({"prompt_audit": True})
        self.start()
        self.assertTrue(self.started(marker))
        self.assertEqual(marker.read_text(), "run --catch-up")

    def test_resume_and_clear_start_it_like_startup(self):
        """Breaks if the default start depends on the session source in the payload."""
        for source in ("startup", "resume", "clear"):
            with self.subTest(source=source):
                marker = self.night(None)
                self.start(source)
                self.assertTrue(self.started(marker))
                self.assertEqual(marker.read_text(), "run --catch-up")

    def test_shadow_and_live_start_it(self):
        """existing. Breaks if the new default narrows the explicit modes that start the catch-up."""
        for mode in ("shadow", "live"):
            with self.subTest(mode=mode):
                marker = self.night({"mode": mode})
                self.start()
                self.assertTrue(self.started(marker))
                self.assertEqual(marker.read_text(), "run --catch-up")

    def test_explicit_off_starts_nothing(self):
        """existing. Breaks if the new default makes the hook start the job for an owner's explicit off."""
        marker = self.night({"mode": "off"})
        self.start()
        self.assertFalse(self.started(marker, tries=15))

    def test_unattended_run_starts_nothing_even_with_the_default(self):
        """Guard for R1.4. Breaks if the default start skips the BRAIN_UNATTENDED check (an unattended
        session is a night job's own worker: it must never start another night job)."""
        marker = self.night(None)
        with mock.patch.dict(os.environ, {"BRAIN_UNATTENDED": "1"}):
            self.start()
        self.assertFalse(self.started(marker, tries=15))

    def test_cloud_session_starts_nothing_even_with_the_default(self):
        """Guard for R1.4. Breaks if the default start skips the CLAUDE_CODE_REMOTE=true check."""
        marker = self.night(None)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            self.start()
        self.assertFalse(self.started(marker, tries=15))


class AcceptanceNightShippedConfigTests(unittest.TestCase):
    """R1.5: the kernel's export override of .brain/config.md."""

    OVERRIDE = (tnc.SRC / "projects/brain-system/init-prompt-v0/kernel/overrides/.brain/config.md")

    def test_shipped_config_carries_the_night_block(self):
        """Breaks if the override's brain-config block lacks `night`, or ships another mode or no prompt_audit."""
        if not self.OVERRIDE.is_file():
            self.skipTest("the export override does not ship in the kit: it is already the brain's own config")
        text = self.OVERRIDE.read_text(encoding="utf-8")
        m = re.search(r"```json brain-config[ \t]*\n(.*?)\n```", text, re.S)
        self.assertIsNotNone(m, "no brain-config block")
        cfg = json.loads(m.group(1))
        self.assertEqual(cfg.get("night"), {"mode": "shadow", "prompt_audit": True})


class AcceptanceNightFreshInstallTests(unittest.TestCase):
    """R1.6: a real export and install; the shipped settings.json really launches the catch-up."""

    KERNEL = tnc.SRC / "projects/brain-system/init-prompt-v0/kernel"
    NOW = "2026-12-14T09:00:00+01:00"
    NIGHT_REL = ".claude/skills/brain-memory/scripts/night_consolidate.py"

    @classmethod
    def edit_config(cls, fn):
        c = cls.brain / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        m = re.search(r"(```json brain-config[ \t]*\n)(.*?)(\n```)", t, re.S)
        cfg = json.loads(m.group(2))
        fn(cfg)
        c.write_text(t[:m.start(2)] + json.dumps(cfg, indent=2, ensure_ascii=False) + t[m.end(2):], encoding="utf-8")

    @classmethod
    def setUpClass(cls):
        if not (cls.KERNEL / "kernel_export.py").is_file():
            raise unittest.SkipTest("kernel_export.py does not ship in the kit: no export to install here")
        cls.tmp = Path(tempfile.mkdtemp()).resolve()
        kit = cls.tmp / "kit"
        p = subprocess.run([sys.executable, "-B", str(cls.KERNEL / "kernel_export.py"), "--out", str(kit)],
                           capture_output=True, text=True, timeout=300)
        if p.returncode != 0:
            raise RuntimeError(f"kernel_export failed: {p.stdout[-1500:]}{p.stderr[-1500:]}")
        cls.brain = cls.tmp / "brain"
        p = subprocess.run([sys.executable, "-B", "install.py", "--target", str(cls.brain), "--owner", "Tester",
                            "--brain-name", "ci-brain", "--no-verify", "--brain-kind", "personal"],
                           cwd=str(kit), capture_output=True, text=True, timeout=300)
        if p.returncode != 0:
            raise RuntimeError(f"install failed: {p.stdout[-1500:]}{p.stderr[-1500:]}")
        cls.edit_config(lambda cfg: cfg.setdefault("pangea", {}).update(auto_update=False))  # no network

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.marker = self.brain / "night-called.txt"
        self.marker.unlink(missing_ok=True)
        stub = self.brain / self.NIGHT_REL
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text("import sys\nfrom pathlib import Path\n"
                        f"Path({str(self.marker)!r}).write_text(' '.join(sys.argv[1:]))\n", encoding="utf-8")

    def registered(self):
        settings = json.loads((self.brain / ".claude/settings.json").read_text(encoding="utf-8"))
        for group in settings.get("hooks", {}).get("SessionStart", []):
            for h in group.get("hooks", []):
                if "journal-auto.py" in h.get("command", ""):
                    return group.get("matcher", ""), h["command"]
        return None, None

    def launch(self, source="startup"):
        matcher, command = self.registered()
        self.assertIsNotNone(command, "journal-auto.py is not registered on SessionStart")
        env = {k: v for k, v in os.environ.items() if k not in ("BRAIN_UNATTENDED", "CLAUDE_CODE_REMOTE")}
        env.update(CLAUDE_PROJECT_DIR=str(self.brain), BRAIN_TEST_NOW=self.NOW)
        payload = {"session_id": "fresh-1", "hook_event_name": "SessionStart", "source": source,
                   "cwd": str(self.brain)}
        subprocess.run(["sh", "-c", command], input=json.dumps(payload), capture_output=True, text=True,
                       env=env, timeout=60)
        for _ in range(50):
            if self.marker.exists():
                return True
            time.sleep(0.1)
        return False

    def test_shipped_settings_register_journal_auto_on_session_start_covering_startup(self):
        """Breaks if the kit's settings.json drops journal-auto.py from SessionStart, or narrows its matcher
        so that startup (or resume, clear) no longer reaches it."""
        matcher, command = self.registered()
        self.assertIsNotNone(command)
        for source in ("startup", "resume", "clear"):
            covers = matcher in ("", "*") or re.fullmatch(matcher, source) is not None
            self.assertTrue(covers, f"matcher {matcher!r} does not cover {source}")

    def test_a_startup_in_a_fresh_install_without_a_night_key_launches_the_catch_up(self):
        """Breaks if the default only exists as a config value: the registered command, run with a startup
        payload in an installed brain with no `night` key, must really start night_consolidate.py run --catch-up."""
        self.edit_config(lambda cfg: cfg.pop("night", None))
        self.assertTrue(self.launch())
        self.assertEqual(self.marker.read_text(), "run --catch-up")

    def test_a_startup_in_a_fresh_install_as_shipped_launches_the_catch_up(self):
        """Breaks if the shipped config (night block included) plus the shipped hook do not start the job."""
        self.edit_config(lambda cfg: cfg.setdefault("night", {}).update(mode="shadow", prompt_audit=True))
        self.assertTrue(self.launch())
        self.assertEqual(self.marker.read_text(), "run --catch-up")


if __name__ == "__main__":
    unittest.main()
