"""Extra mutation tests: .mcp.json before scope approval (migration 0082)."""
from __future__ import annotations

import copy
import json
import unittest

from test_lints import BRAIN_LINT, LintCase

KERNEL = {"mcpServers": {"brain": {"command": "python3", "args": [
    "${CLAUDE_PROJECT_DIR:-.}/.claude/mcp/brain_mcp.py", "--max-sensitivity", "private"]}}}
MSG = ".mcp.json exists before scope approval"


class TestKernelMcpExtra(LintCase):
    def _lint(self, text):
        self.f.empty_kernel()
        self.f.pre_scope()
        self.f.w(".mcp.json", text)
        return self.f.run(BRAIN_LINT, "--bootstrap")

    def _variant(self, mutate):
        data = copy.deepcopy(KERNEL)
        mutate(data)
        return json.dumps(data)

    def test_extra_top_level_key_is_an_error(self):
        _, out = self._lint(self._variant(lambda d: d.update({"other": 1})))
        self.assertIn(MSG, out)

    def test_extra_key_in_brain_server_is_an_error(self):
        _, out = self._lint(self._variant(lambda d: d["mcpServers"]["brain"].update({"env": {}})))
        self.assertIn(MSG, out)

    def test_extra_argument_is_an_error(self):
        _, out = self._lint(self._variant(lambda d: d["mcpServers"]["brain"]["args"].append("--root")))
        self.assertIn(MSG, out)

    def test_other_ceilings_are_errors(self):
        for ceiling in ("internal", "public"):
            _, out = self._lint(self._variant(
                lambda d: d["mcpServers"]["brain"]["args"].__setitem__(2, ceiling)))
            self.assertIn(MSG, out, ceiling)

    def test_other_command_is_an_error(self):
        _, out = self._lint(self._variant(lambda d: d["mcpServers"]["brain"].update({"command": "node"})))
        self.assertIn(MSG, out)

    def test_other_script_path_is_an_error(self):
        _, out = self._lint(self._variant(
            lambda d: d["mcpServers"]["brain"]["args"].__setitem__(0, "./evil.py")))
        self.assertIn(MSG, out)

    def test_invalid_json_is_an_error_without_crash(self):
        _, out = self._lint('{"mcpServers": ')
        self.assertIn(MSG, out)
        self.assertNotIn("Traceback", out)

    def test_json_array_or_scalar_is_an_error(self):
        for text in ("[]", "null", "42", '"brain"'):
            _, out = self._lint(text)
            self.assertIn(MSG, out, text)

    def test_empty_servers_object_is_an_error(self):
        _, out = self._lint('{"mcpServers": {}}')
        self.assertIn(MSG, out)

    def test_exact_kernel_registration_is_accepted_compact_or_pretty(self):
        for text in (json.dumps(KERNEL), json.dumps(KERNEL, indent=4) + "\n"):
            _, out = self._lint(text)
            self.assertNotIn(MSG, out)

    def test_non_utf8_bytes_is_an_error_without_crash(self):
        self.f.empty_kernel()
        self.f.pre_scope()
        (self.f.root / ".mcp.json").write_bytes(b"\xff\xfe{}")
        _, out = self.f.run(BRAIN_LINT, "--bootstrap")
        self.assertIn(MSG, out)
        self.assertNotIn("Traceback", out)


if __name__ == "__main__":
    unittest.main()
