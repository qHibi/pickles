"""The test runner: ``pickles test``.

Every ``src/tests/**/*.pk`` is run and its output compared with the ``.expected``
file beside it. Programs that run without error are also compiled to Lua and
run there, and must print the same.
"""

from __future__ import annotations

import difflib
import io
import os
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

from ..errors import PKError
from .commands import RECURSION_LIMIT, run_source

package_dir = Path(__file__).resolve().parent.parent
tests_dir = package_dir.parent / "tests"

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

        self.target.write(ANSI_RE.sub("", data))
        return len(s)

    def flush(self) -> None:
        if self._pending:
            self.target.write(ANSI_RE.sub("", self._pending))
            self._pending = ""
        self.target.flush()


def run_and_capture(source: str, path: str, directory: Path | None = None) -> str:
    """Run ``source`` and return everything it printed, plus any error."""
    buffer = io.StringIO()
    with redirect_stdout(StripANSIStream(buffer)):
        try:
            run_source(source, path, directory=directory)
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


def test_cases(filters: list[str] | None = None) -> list[Path]:
    """Every test program (optionally only those whose path contains a filter).

    Files and folders starting with ``_`` are helpers for the tests (modules
    they ``use``), not tests themselves.
    """
    return sorted(
        case
        for case in tests_dir.rglob("*.pk")
        if not any(part.startswith("_") for part in case.relative_to(tests_dir).parts)
        and (not filters or any(f in case.relative_to(tests_dir).as_posix() for f in filters))
    )


def lua_runner():
    """Something that runs a compiled program and returns what it printed.

    Uses the ``lupa`` package if it is installed, otherwise a ``lua`` program on
    the PATH; None if there is neither. The program is an ``Output``: its files
    are written to a temporary folder so ``require`` finds the modules.
    """
    import shutil
    import subprocess
    import tempfile

    try:
        from lupa import LuaRuntime
    except ImportError:
        LuaRuntime = None
    program = next((p for name in ("lua", "lua5.4", "lua5.3") if (p := shutil.which(name))), None)
    if LuaRuntime is None and program is None:
        return None

    def run(bundle) -> str:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, text in {"main.lua": bundle.main, **bundle.files}.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            if LuaRuntime is not None:
                printed: list[str] = []
                lua = LuaRuntime()
                lua.globals()["__pk_write"] = printed.append  # see lua_runtime.lua
                lua.execute(f"package.path = {str(root)!r} .. '/?.lua;' .. package.path")
                lua.execute(bundle.main)
                return "".join(printed)
            done = subprocess.run([program, "main.lua"], cwd=root, capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                raise RuntimeError(done.stderr.strip())
            return done.stdout

    return run


def run_lua_tests(cases: list[Path]) -> tuple[int, int]:
    """Compile every program that runs without error and check Lua prints the same.

    Returns ``(how many ran, how many failed)``. Programs that use things the
    Lua target does not support (Python interop) are skipped.
    """
    from ..compilers import CompileError, compile_bundle

    run = lua_runner()
    if run is None:
        print("\n[skip] lua tests: install `lupa` or put a `lua` program on the PATH")
        return 0, 0

    ok   = "\x1b[1m[\x1b[92mok\x1b[39m]"
    fail = "\x1b[1m[\x1b[91mFAIL\x1b[39m]"
    print()
    total = failed = 0
    for case in cases:
        name = case.relative_to(tests_dir)
        if "errors" in name.parts:
            continue
        try:
            bundle = compile_bundle(case.read_text(), "lua", str(name), directory=case.parent)
        except CompileError:
            print(f"[skip]  lua  {name}")
            continue
        total += 1
        expected = case.with_suffix(".expected").read_text()
        try:
            actual = run(bundle)
        except Exception as error:  # a Lua runtime error or crash
            actual = f"{type(error).__name__}: {error}\n"
        if actual == expected:
            print(f"{ok}    lua  {name}", end="\x1b[0m\n")
            continue
        failed += 1
        print(f"{fail}  lua  {name}", end="\x1b[0m\n")
        print("\n".join(color_unified_diff(
            expected.splitlines(), actual.splitlines(), "interpreter", "lua", lineterm=""
        )))
    return total, failed


def test_command(args) -> None:
    """Run the tests; ``args`` has ``names``, ``overwrite`` and ``lua``."""
    sys.setrecursionlimit(RECURSION_LIMIT)
    # Errors inside a module name its file relative to the working directory,
    # so run from the project root to make that the same everywhere.
    os.chdir(package_dir.parent.parent)
    cases = test_cases(args.names)
    if not cases:
        print(f"No tests match {', '.join(args.names)}", file=sys.stderr)
        sys.exit(2)
    failed = 0

    ok   = "\x1b[1m[\x1b[92mok\x1b[39m]"
    fail = "\x1b[1m[\x1b[91mFAIL\x1b[39m]"

    for case in cases:
        name = case.relative_to(tests_dir)
        expected_file = case.with_suffix(".expected")
        if not expected_file.exists() and not args.overwrite:
            print(f"FAIL  {name}  (missing {expected_file.name})")
            failed += 1
            continue

        actual = run_and_capture(case.read_text(), name, directory=case.parent)
        if args.overwrite:
            print(f"{ok}    {name}", end="\x1b[0m\n")
            expected_file.write_text(actual)
            continue
        expected = expected_file.read_text()
        if actual == expected:
            print(f"{ok}    {name}", end="\x1b[0m\n")
            continue

        failed += 1
        print(f"{fail}  {name}", end="\x1b[0m\n")
        print("\n".join(color_unified_diff(
            expected.splitlines(), actual.splitlines(), "expected", "actual", lineterm=""
        )))

    total = len(cases)
    if args.lua and not args.overwrite:
        lua_total, lua_failed = run_lua_tests(cases)
        total += lua_total
        failed += lua_failed

    print(f"\n{total - failed}/{total} passed")
    sys.exit(1 if failed else 0)
