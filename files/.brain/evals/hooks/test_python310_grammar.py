"""Every Python file a brain ships parses on Python 3.10, the oldest version the public CI runs.

Python 3.12 (PEP 701) relaxed f-strings: an expression inside {} may reuse the enclosing quote,
hold a backslash or a comment, and span lines in a single-quoted f-string. Older Pythons refuse
the whole file with a SyntaxError, so a kit test written on a newer Python fails to import on
3.10 (Pangea 0.3.64: test_gate_round6.py). ast.parse(feature_version=(3, 10)) does not catch
the f-string forms, so the check reads the tokens; ast.parse(feature_version=(3, 10)) still
catches the other newer grammar (except*, type aliases, generic defs). On Python < 3.12 compiling
the file is the check.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_python310_grammar.py -v
"""
from __future__ import annotations

import ast
import io
import sys
import tokenize
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# Folders whose Python a kit brain ships (kernel_export.INCLUDE), plus the kernel's own
# install and update scripts where this is the origin brain.
# kernel_export.SHIPPED and SHIPPED_FILES add files kept under projects/ in the origin brain.
SCANNED = (".claude", ".brain", "projects/project-template", "projects/brain-system/init-prompt-v0/kernel",
           "projects/brain-system/brain-corrections/global-skills/handoff", "projects/brain-system/brain-check")
SKIP_PARTS = {"__pycache__", "node_modules", ".git", "runtime.nosync"}
SKIP_PREFIXES = (".claude/worktrees/",)  # agents' isolated checkouts of other branches
HAS_FSTRING_TOKENS = hasattr(tokenize, "FSTRING_START")


def quote_of(token_text: str) -> str:
    """The quote that delimits a string or f-string start token: ', ", ''' or \"\"\"."""
    body = token_text.lstrip("rRbBuUfFtT")
    return body[:3] if body[:3] in ("'''", '"""') else body[:1]


def problems(source: str) -> list[str]:
    """3.12-only f-string forms in source, as 'line N: what'. Needs Python >= 3.12."""
    found = []
    stack: list[str] = []  # quotes of the enclosing f-strings, innermost last
    lines = source.splitlines()
    prev_kind, prev_end = None, 0
    tstring = getattr(tokenize, "TSTRING_START", None)
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        kind, text, line = tok.type, tok.string, tok.start[0]
        last_kind, last_end, prev_kind, prev_end = prev_kind, prev_end, kind, tok.end[0]
        if kind == tstring:
            found.append(f"line {line}: template string (Python 3.14+)")
        if (stack and line > last_end and last_kind not in (tokenize.FSTRING_MIDDLE, tokenize.FSTRING_START)
                and lines[last_end - 1].endswith("\\")):
            found.append(f"line {last_end}: line continuation inside an f-string expression")
        if kind == tokenize.FSTRING_MIDDLE and len(stack) > 1 and "\\" in text:
            found.append(f"line {line}: backslash in an f-string nested inside an f-string expression")
        if kind == tokenize.FSTRING_END:
            if stack:
                stack.pop()
            continue
        if stack and kind in (tokenize.STRING, tokenize.FSTRING_START):
            q = quote_of(text)
            if any(q[0] == outer[0] and (len(outer) == 1 or q == outer) for outer in stack):
                found.append(f"line {line}: quote {q} reused inside an f-string")
            if kind == tokenize.STRING and "\\" in text:
                found.append(f"line {line}: backslash inside an f-string expression")
        elif stack and kind == tokenize.COMMENT:
            found.append(f"line {line}: comment inside an f-string expression")
        elif stack and kind == tokenize.NL and len(stack[-1]) == 1:
            found.append(f"line {line}: line break inside a single-quoted f-string expression")
        if kind == tokenize.FSTRING_START:
            stack.append(quote_of(text))
    return found


def shipped_python(root: Path) -> list[Path]:
    out = []
    for rel in SCANNED:
        base = root / rel
        if base.is_dir():
            out += [p for p in sorted(base.rglob("*.py")) if not SKIP_PARTS & set(p.relative_to(root).parts)
                    and not p.relative_to(root).as_posix().startswith(SKIP_PREFIXES)]
    return out


class Python310Grammar(unittest.TestCase):
    @unittest.skipUnless(HAS_FSTRING_TOKENS, "the token check needs Python 3.12+")
    def test_detector_flags_each_312_only_form(self):
        bad = {
            "same quote": 'x = f"{d["k"]}"\n',
            "nested f-string, same quote": "x = f'{f'{y}'}'\n",
            "backslash": 'x = f"{chr(10).join(\'\\n\')}"\n',
            "comment": 'x = f"""{y # c\n}"""\n',
            "line break": 'x = f"{y +\n z}"\n',
            "backslash in a nested f-string": 'x = f"{f\'a\\nb\'}"\n',
            "line continuation": 'x = f"""{a + \\\n b}"""\n',
        }
        if hasattr(tokenize, "TSTRING_START"):
            bad["template string"] = 'x = t"{y}"\n'
        for name, src in bad.items():
            with self.subTest(name):
                self.assertTrue(problems(src), src)

    @unittest.skipUnless(HAS_FSTRING_TOKENS, "the token check needs Python 3.12+")
    def test_detector_passes_forms_valid_on_310(self):
        good = (
            "x = f\"{d['k']}\"\n",
            "x = f'''{d[\"k\"]} {d['j'] if 0 else 1}'''\n",
            'x = f"{y!r:>{w}} {{literal}} \\n"\n',
            'x = f"""{y +\n z}"""\n',
            "x = (f'{a}'\n     f'{b}')\n",
            'x = f"""a \\\nb {y}"""\n',
            'x = 1 + \\\n    f"{y}"\n',
        )
        for src in good:
            with self.subTest(src=src):
                self.assertEqual(problems(src), [])

    def test_every_shipped_file_parses_on_310(self):
        files = shipped_python(ROOT)
        self.assertTrue(files, "no Python files found under the scanned folders")
        bad = []
        for path in files:
            src = path.read_text(encoding="utf-8")
            rel = path.relative_to(ROOT)
            if HAS_FSTRING_TOKENS:
                bad += [f"{rel} {p}" for p in problems(src)]
                try:
                    ast.parse(src, str(rel), feature_version=(3, 10))
                except SyntaxError as e:
                    bad.append(f"{rel} line {e.lineno}: {e.msg}")
            else:
                try:
                    compile(src, str(rel), "exec", dont_inherit=True)
                except SyntaxError as e:
                    bad.append(f"{rel} line {e.lineno}: {e.msg}")
        self.assertEqual(bad, [], "Python 3.12-only syntax in shipped files")


if __name__ == "__main__":
    unittest.main()
