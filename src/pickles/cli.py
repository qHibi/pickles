"""Command-line entry points: run a file, the REPL, and the test runner."""

from __future__ import annotations

import difflib
import io
import sys
from contextlib import redirect_stdout
from functools import cache
from pathlib import Path

from lark import Lark
from lark.exceptions import UnexpectedInput, UnexpectedToken

from .errors import PKError
from .interpreter import Program

package_dir = Path(__file__).resolve().parent
tests_dir = package_dir.parent / "tests"

# Every pickles call uses a number of Python frames, so deep recursion in a
# pickles program needs more headroom than Python's default.
RECURSION_LIMIT = 20_000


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


def run_source(source: str, program: Program | None = None) -> Program:
    """Parse and run ``source``. Raises ``PKError`` on any error."""
    program = program or Program()
    program.source = source
    try:
        program.run(parse(source))
    except RecursionError:
        raise PKError(
            "RecursionError", "Maximum recursion depth exceeded", source=source
        ) from None
    return program


def run_file(path: str | Path) -> None:
    sys.setrecursionlimit(RECURSION_LIMIT)
    try:
        run_source(Path(path).read_text())
    except PKError as error:
        print(error.format(), file=sys.stderr)
        sys.exit(1)


def repl() -> None:
    sys.setrecursionlimit(RECURSION_LIMIT)
    program = Program()
    while True:
        try:
            source = input(">>> ")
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
        run_file(sys.argv[1])
    else:
        repl()


def run_and_capture(source: str) -> str:
    """Run ``source`` and return everything it printed, plus any error."""
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        try:
            run_source(source)
        except PKError as error:
            print(error.format())
    return buffer.getvalue()


def run_tests() -> None:
    """Run every ``tests/**/*.pk`` and compare its output to ``*.expected``."""
    sys.setrecursionlimit(RECURSION_LIMIT)
    cases = sorted(tests_dir.rglob("*.pk"))
    failed = 0

    for case in cases:
        name = case.relative_to(tests_dir)
        expected_file = case.with_suffix(".expected")
        if not expected_file.exists():
            print(f"FAIL  {name}  (missing {expected_file.name})")
            failed += 1
            continue

        expected = expected_file.read_text()
        actual = run_and_capture(case.read_text())
        if actual == expected:
            print(f"ok    {name}")
            continue

        failed += 1
        print(f"FAIL  {name}")
        diff = difflib.unified_diff(
            expected.splitlines(),
            actual.splitlines(),
            "expected",
            "actual",
            lineterm="",
        )
        for line in diff:
            print("      " + line)

    print(f"\n{len(cases) - failed}/{len(cases)} passed")
    sys.exit(1 if failed else 0)
