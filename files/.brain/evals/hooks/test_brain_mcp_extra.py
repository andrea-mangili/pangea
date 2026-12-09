"""Extra tests for the brain MCP server, written from item-23-mcp-server-spec.md.

Reuses the helpers of the locked acceptance class; only test_extra_* run here."""
from __future__ import annotations

import json
import unittest

from test_brain_mcp_acceptance import AcceptanceMcpServerTests as _A


class ExtraMcpServerTests(_A):
    def test_extra_unterminated_frontmatter_is_restricted_and_invisible(self):
        # spec 3: first line '---' and no closing '---' line -> restricted, even at ceiling private
        root = self.brain({
            "wiki/open.md": "---\ntitle: Unterminated-Xyzzy\nsensitivity: public\nzebra\n",
            "wiki/ok.md": self.fm("zebra\n", title="Fine", sensitivity="public"),
            "memory/insights/open.md": "---\nid: m1\nzebra\n",
            "journal/2026/01/2026-01-02.md": "---\nzebra\n",
            ".claude/skills/open/SKILL.md": "---\nname: open\ndescription: zebra\n",
        })
        hits = self.results(root, "wiki_search", {"query": "zebra"})
        self.assertEqual(self.paths(hits), ["wiki/ok.md"])
        self.assertEqual(self.results(root, "memory_recall", {"query": "zebra"}), [])
        self.assertEqual(self.results(root, "journal_lookup", {"query": "zebra"}), [])
        self.assertEqual(self.results(root, "journal_lookup", {"date": "2026-01-02"}),
                         [{"date": "2026-01-02", "found": False}])
        self.assertEqual(self.results(root, "skill_list", {}), [])
        self.assertEqual(self.results(root, "skill_get", {"name": "open"}),
                         [{"name": "open", "found": False}])

    def test_extra_unterminated_file_does_not_break_other_calls(self):
        root = self.brain({"wiki/open.md": "---\nzebra\n",
                           "wiki/b.md": self.fm("zebra\n", title="B")})
        resp = self.call(root, "wiki_search", {"query": "zebra"})
        self.assertIs(resp["result"]["isError"], False, resp)

    # ---- mutation round 1 (requirement: module docstring, spec item 23) ----

    def test_extra_memory_id_comes_from_frontmatter_else_filename(self):
        root = self.brain({
            "memory/insights/file-a.md": self.fm("zebra\n", id="mem-explicit", type="preference"),
            "memory/insights/file-b.md": self.fm("zebra\n", type="preference"),
        })
        hits = self.results(root, "memory_recall", {"query": "zebra"})
        self.assertEqual({h["path"]: h["id"] for h in hits},
                         {"memory/insights/file-a.md": "mem-explicit",
                          "memory/insights/file-b.md": "file-b"})

    def test_extra_memory_limit_default_ten_and_bounds(self):
        files = {"memory/insights/m%02d.md" % i: self.fm("zebra\n", type="x") for i in range(12)}
        root = self.brain(files)
        self.assertEqual(len(self.results(root, "memory_recall", {"query": "zebra"})), 10)
        self.assertEqual(len(self.results(root, "memory_recall", {"query": "zebra", "limit": 1})), 1)
        self.assertEqual(len(self.results(root, "memory_recall", {"query": "zebra", "limit": 50})), 12)
        for bad in (0, 51):
            self.err_text(self.call(root, "memory_recall", {"query": "zebra", "limit": bad}))
        root11 = self.brain({"memory/insights/m%02d.md" % i: self.fm("zebra\n") for i in range(11)})
        self.assertEqual(len(self.results(root11, "memory_recall", {"query": "zebra"})), 10)

    def test_extra_journal_limit_one_is_valid_zero_is_not(self):
        root = self.brain({"journal/2026/01/2026-01-0%d.md" % d: self.fm("zebra\n") for d in (1, 2, 3)})
        hits = self.results(root, "journal_lookup", {"query": "zebra", "limit": 1})
        self.assertEqual([h["date"] for h in hits], ["2026-01-03"])
        self.err_text(self.call(root, "journal_lookup", {"query": "zebra", "limit": 0}))

    def test_extra_missing_area_folders_give_empty_results(self):
        root = self.brain()
        self.assertEqual(self.results(root, "wiki_search", {"query": "zebra"}), [])
        self.assertEqual(self.results(root, "memory_recall", {"query": "zebra"}), [])
        self.assertEqual(self.results(root, "journal_lookup", {"query": "zebra"}), [])
        self.assertEqual(self.results(root, "skill_list", {}), [])

    def test_extra_symlink_to_file_outside_its_area_is_not_served(self):
        root = self.brain({"wiki/ok.md": self.fm("synthetic\n", title="Ok"),
                           "AGENTS.md": "# Synthetic brain\nsynthetic\n"})
        (root / "wiki" / "leak.md").symlink_to(root / "AGENTS.md")
        (root / "memory" / "insights").mkdir(parents=True)
        (root / "memory" / "insights" / "leak.md").symlink_to(root / "AGENTS.md")
        hits = self.results(root, "wiki_search", {"query": "synthetic"})
        self.assertEqual(self.paths(hits), ["wiki/ok.md"])
        self.assertEqual(self.results(root, "memory_recall", {"query": "synthetic"}), [])

    def test_extra_title_hit_outweighs_two_body_hits_but_not_three(self):
        # score = occurrences in text + 2 * occurrences in title (spec: title weighs double)
        root = self.brain({
            "wiki/a.md": self.fm("filler\n", title="Zebra"),            # 1 + 2 = 3
            "wiki/b.md": self.fm("zebra zebra zebra x\n", title="Plain"),  # 3 -> ties with a
            "wiki/c.md": self.fm("zebra zebra\n", title="Plain"),        # 2
        })
        hits = self.results(root, "wiki_search", {"query": "zebra"})
        self.assertEqual(self.paths(hits), ["wiki/a.md", "wiki/b.md", "wiki/c.md"])
        root2 = self.brain({
            "wiki/a.md": self.fm("filler\n", title="Zebra"),            # 3
            "wiki/b.md": self.fm("zebra zebra zebra zebra x\n", title="Plain"),  # 4
        })
        hits = self.results(root2, "wiki_search", {"query": "zebra"})
        self.assertEqual(self.paths(hits), ["wiki/b.md", "wiki/a.md"])

    def test_extra_memory_best_match_first_not_path_order(self):
        root = self.brain({
            "memory/insights/a.md": self.fm("zebra\n"),
            "memory/insights/b.md": self.fm("zebra zebra zebra\n"),
        })
        hits = self.results(root, "memory_recall", {"query": "zebra"})
        self.assertEqual(self.paths(hits), ["memory/insights/b.md", "memory/insights/a.md"])

    def test_extra_frontmatter_value_quotes_are_stripped_only_when_they_match(self):
        def page(title):
            return "---\ntitle: %s\nsensitivity: public\n---\nzebra\n" % title
        root = self.brain({
            "wiki/q1.md": page('"Quoted Title"'),
            "wiki/q2.md": page("'Single'"),
            "wiki/q3.md": page('""'),
            "wiki/q4.md": page('"'),
            "wiki/q5.md": page("\"abc'"),
            "wiki/q6.md": page("xax"),
            "wiki/q7.md": page('"ab"'),
            "wiki/q8.md": "---\n title: Indented\nsensitivity: public\n---\nzebra\n",
        })
        hits = self.results(root, "wiki_search", {"query": "zebra"})
        self.assertEqual({h["path"][5:-3]: h["title"] for h in hits}, {
            "q1": "Quoted Title", "q2": "Single", "q3": "q3", "q4": '"', "q5": "\"abc'",
            "q6": "xax", "q7": "ab", "q8": "q8"})

    # ---- mutation round 1: protocol, schema, truncation --------------------

    def _tools(self):
        root = self.brain()
        rc, msgs, err = self.rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}], root)
        self.assertEqual(rc, 0, err)
        return {t["name"]: t for t in msgs[0]["result"]["tools"]}

    def test_extra_schema_limit_and_default_flags_match_runtime_behaviour(self):
        tools = self._tools()
        lim = {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}
        for name in ("wiki_search", "memory_recall", "journal_lookup"):
            self.assertEqual(tools[name]["inputSchema"]["properties"]["limit"], lim, name)
        self.assertEqual(tools["memory_recall"]["inputSchema"]["properties"]["include_inactive"],
                         {"type": "boolean", "default": False})

    def test_extra_untruncated_result_says_truncated_false(self):
        root = self.brain({"wiki/a.md": self.fm("zebra\n", title="A")})
        _, payload, _ = self.data(self.call(root, "wiki_search", {"query": "zebra"}))
        self.assertIs(payload["truncated"], False)

    def test_extra_invalid_requests(self):
        root = self.brain()
        msgs = [
            {"jsonrpc": "1.0", "id": 7, "method": "ping"},       # wrong version, has id
            {"jsonrpc": "2.0", "id": 8, "method": 5},            # method not a string
            {"id": 9, "method": "ping"},                          # no jsonrpc
            {"jsonrpc": "1.0", "method": "ping"},                 # invalid but a notification: silent
            5, '"ping"', None,                                   # not objects
            {"jsonrpc": "2.0", "id": 10, "method": "ping"},       # valid, last
        ]
        rc, out, err = self.rpc(msgs, root)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, [
            {"jsonrpc": "2.0", "id": 7, "error": {"code": -32600, "message": "invalid request"}},
            {"jsonrpc": "2.0", "id": 8, "error": {"code": -32600, "message": "invalid request"}},
            {"jsonrpc": "2.0", "id": 9, "error": {"code": -32600, "message": "invalid request"}},
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}},
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}},
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}},
            {"jsonrpc": "2.0", "id": 10, "result": {}},
        ])

    def test_extra_stdout_is_pure_ascii_json(self):
        root = self.brain({"wiki/a.md": self.fm("zebra é中\n", title="Café")})
        rc, out, err = self._serve([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": "wiki_search",
                                                "arguments": {"query": "zebra"}}}],
                                   root, ["--max-sensitivity", "private"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(out.isascii(), out)
        text = json.loads(out)["result"]["content"][0]["text"]
        self.assertIn("Café", text)  # the inner JSON keeps real characters, only the wire is ASCII
        payload = self.data(json.loads(out))[1]
        self.assertEqual(payload["results"][0]["title"], "Café")

    # in-process: faults no input can provoke over stdio

    def _module(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("brain_mcp_under_test", str(self.SERVER))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_extra_a_failing_tool_is_an_internal_error_result(self):
        import contextlib
        import io
        mod = self._module()
        root = self.brain()

        def boom(b, a):
            raise RuntimeError("boom")
        mod.TOOLS["skill_list"] = (boom, "d", {})
        with contextlib.redirect_stderr(io.StringIO()):
            reply = mod.handle(mod.Brain(root, "private"),
                               {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                "params": {"name": "skill_list", "arguments": {}}})
        self.assertEqual(reply, {"jsonrpc": "2.0", "id": 4, "result": {
            "content": [{"type": "text", "text": "internal error"}], "isError": True}})

    def test_extra_a_crash_in_handle_is_a_32603_reply_with_the_request_id(self):
        import contextlib
        import io
        mod = self._module()
        root = self.brain()

        def boom(b, m):
            raise RuntimeError("boom")
        mod.handle = boom
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            mod.serve(mod.Brain(root, "private"),
                      [b'{"jsonrpc": "2.0", "id": 9, "method": "ping"}\n'])
        self.assertEqual(json.loads(out.getvalue()),
                         {"jsonrpc": "2.0", "id": 9, "error": {"code": -32603, "message": "internal error"}})

    # truncation at 20000 characters

    def _size_brain(self, title_len, with_second=False):
        files = {"wiki/a.md": self.fm("zebra\n", title="t" * title_len)}
        if with_second:
            files["wiki/z.md"] = self.fm("zebra\n", title="zz")
        return self.brain(files)

    def _wiki(self, root):
        _, payload, text = self.data(self.call(root, "wiki_search", {"query": "zebra"}))
        return payload, text

    def test_extra_output_of_exactly_20000_chars_is_not_truncated(self):
        t0 = 10
        _, base = self._wiki(self._size_brain(t0))
        title_len = t0 + (20000 - len(base))
        payload, text = self._wiki(self._size_brain(title_len))
        self.assertEqual(len(text), 20000)
        self.assertIs(payload["truncated"], False)
        self.assertEqual(len(payload["results"]), 1)

    def test_extra_fewer_results_are_kept_when_they_fit_exactly(self):
        t0 = 10
        _, base = self._wiki(self._size_brain(t0))
        # one hit alone, marked truncated (4 chars "true"), is exactly 20000 chars
        title_len = t0 + (20001 - len(base))
        payload, text = self._wiki(self._size_brain(title_len, with_second=True))
        self.assertEqual(len(text), 20000)
        self.assertIs(payload["truncated"], True)
        self.assertEqual([h["path"] for h in payload["results"]], ["wiki/a.md"])

    def test_extra_a_single_result_too_big_without_text_gives_empty_truncated(self):
        payload, text = self._wiki(self._size_brain(30000))
        self.assertLessEqual(len(text), 20000)
        self.assertIs(payload["truncated"], True)
        self.assertEqual(payload["results"], [])

    def test_extra_long_text_is_cut_to_the_longest_prefix_that_fits(self):
        files = {}
        originals = {}
        for i in range(12):
            body = ("abc def " * 6000)[: 25000 + i * 37]
            name = "big%02d" % i
            files[".claude/skills/%s/SKILL.md" % name] = "---\nname: %s\n---\n%s" % (name, body)
            originals[name] = files[".claude/skills/%s/SKILL.md" % name]
        root = self.brain(files)
        msgs = self.calls(root, [("skill_get", {"name": n}) for n in sorted(originals)])
        for name, resp in zip(sorted(originals), msgs):
            _, payload, text = self.data(resp)
            self.assertEqual(len(text), 20000, name)
            self.assertIs(payload["truncated"], True)
            cut = payload["results"][0]["text"]
            self.assertTrue(originals[name].startswith(cut))
            self.assertGreater(len(cut), 19000)


if __name__ == "__main__":
    unittest.main()
