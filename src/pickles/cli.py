"""Command-line entry points: run a file, the REPL, and the test runner."""

from __future__ import annotations

import difflib
import io
import sys
import re

from contextlib import redirect_stdout
from functools import cache
from pathlib import Path

from lark import Lark
from lark.exceptions import UnexpectedInput, UnexpectedToken

from .errors import PKError
from .interpreter import Program
from .highlighter import highlight
from .editor import CodeEditor

package_dir = Path(__file__).resolve().parent
tests_dir = package_dir.parent / "tests"

# Every pickles call uses a number of Python frames, so deep recursion in a
# pickles program needs more headroom than Python's default.
RECURSION_LIMIT = 20_000

from contextlib import redirect_stdout

ANSI_RE = re.compile(
    r"\x1b(?:"
    r"\[[0-?]*[ -/]*[@-~]"          # CSI sequences (colors, cursor movement, modes)
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC sequences (hyperlinks, window titles)
    r"|[@-Z\\-_]"                    # 2-byte Fe sequences
    r")"
)


class StripANSIStream(io.TextIOBase):
    def __init__(self, target):
        self.target = target
        self._pending = ""

    def write(self, s: str) -> int:
        data = self._pending + s
        self._pending = ""

        # Hold back a trailing incomplete escape sequence until the next write()
        esc_idx = data.rfind("\x1b")
        if esc_idx != -1 and not ANSI_RE.match(data, esc_idx):
            self._pending = data[esc_idx:]
            data = data[:esc_idx]

        cleaned = ANSI_RE.sub("", data)
        self.target.write(cleaned)
        return len(s)

    def flush(self) -> None:
        if self._pending:
            self.target.write(ANSI_RE.sub("", self._pending))
            self._pending = ""
        self.target.flush()

@cache
def build_parser() -> Lark:
    return Lark.open(
        "grammar.lark",
        rel_to=__file__,
        start="start",
        parser="lalr",
        propagate_positions=True,
    )


def create_env(with_interpreter: bool = False):
    """Return ``(parser, program)``; ``program`` is None unless asked for."""
    return build_parser(), Program() if with_interpreter else None


def parse(source: str):
    try:
        return build_parser().parse(source)
    except UnexpectedInput as e:
        if isinstance(e, UnexpectedToken):
            message = f"Unexpected token {str(e.token)!r}"
        else:
            message = "Unexpected input"
        raise PKError(
            "SyntaxError",
            message,
            max(e.line, 1),
            max(e.column, 1),
            source=source,
        ) from None


def run_source(source: str, path: str, program: Program | None = None, show_ast=False) -> Program:
    """Parse and run ``source``. Raises ``PKError`` on any error."""
    program = program or Program(
        parser=build_parser()
    )
    program.source = source
    program.source_path = path
    try:
        ast = parse(source)
        if show_ast: print(ast)
        program.run(ast)
    except RecursionError:
        raise PKError(
            "RecursionError", "Maximum recursion depth exceeded", source=source
        ) from None
    return program


def run_file(path: str | Path, show_ast=False) -> None:
    sys.setrecursionlimit(RECURSION_LIMIT)
    try:
        run_source(Path(path).read_text(), path, show_ast=show_ast)
    except PKError as error:
        print(error.format(), file=sys.stderr)
        sys.exit(1)


def repl() -> None:
    sys.setrecursionlimit(RECURSION_LIMIT)
    program = Program(
        parser=build_parser()
    )
    ed = CodeEditor()
    while True:
        try:
            source = ed.read()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        try:
            run_source(source, program)
        except PKError as error:
            print(error.format())


def main() -> None:
    """``main`` runs a file if given one, otherwise starts the REPL."""
    if len(sys.argv) > 1:
        run_file(
            sys.argv[1],
            show_ast="-show-ast" in sys.argv
        )
    else:
        repl()


def run_and_capture(source: str, path: str) -> str:
    """Run ``source`` and return everything it printed, plus any error."""
    buffer = io.StringIO()
    with redirect_stdout(StripANSIStream(buffer)):
        try:
            run_source(source, path)
        except PKError as error:
            print(error.format())
    return buffer.getvalue()

def color_unified_diff(old_lines, new_lines, a, b, **kwargs):
    for line in difflib.unified_diff(old_lines, new_lines, fromfile=a, tofile=b, **kwargs):
        if line.startswith("---"):
            yield f"\x1b[32m{line}\x1b[0m"
        elif line.startswith("+++"):
            yield f"\x1b[31m{line}\x1b[0m"
        elif line.startswith("@@"):
            yield f"\x1b[36m{line}\x1b[0m"
        elif line.startswith("+"):
            yield f"\x1b[1;32m{line}\x1b[0m"
        elif line.startswith("-"):
            yield f"\x1b[1;31m{line}\x1b[0m"
        else:
            yield f"\x1b[2m{line}\x1b[0m"

def show_color() -> None:
    print(
        highlight(Path(sys.argv[1]).read_text().replace("\t", "  "))
    )

def run_tests() -> None:
    """Run every ``tests/**/*.pk`` and compare its output to ``*.expected``."""
    overwrite = "-overwrite" in sys.argv
    
    sys.setrecursionlimit(RECURSION_LIMIT)
    cases = sorted(tests_dir.rglob("*.pk"))
    failed = 0

    ok   = "\x1b[1m[\x1b[92mok\x1b[39m]"
    fail = "\x1b[1m[\x1b[91mFAIL\x1b[39m]"

    for case in cases:
        name = case.relative_to(tests_dir)
        expected_file = case.with_suffix(".expected")
        if not expected_file.exists():
            print(f"FAIL  {name}  (missing {expected_file.name})")
            failed += 1
            continue

        expected = expected_file.read_text()
        actual = run_and_capture(case.read_text(), name)
        if overwrite:
            print(f"{ok}    {name}", end="\x1b[0m\n")
            expected_file.write_text(actual)
            continue
        if actual == expected:
            print(f"{ok}    {name}", end="\x1b[0m\n")
            continue

        failed += 1
        print(f"{fail}  {name}", end="\x1b[0m\n")
        diff = color_unified_diff(
            expected.splitlines(),
            actual.splitlines(),
            "expected",
            "actual",
            lineterm="",
        )
        print("\n".join(diff))

    print(f"\n{len(cases) - failed}/{len(cases)} passed")
    sys.exit(1 if failed else 0)
