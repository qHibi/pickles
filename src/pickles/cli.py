"""Command-line entry points: run a file, the REPL, and the test runner."""

from __future__ import annotations

import difflib
import io
import os
import sys
import re
import time

from contextlib import redirect_stdout
from pathlib import Path

from .errors import PKError
from .interpreter import Program
from .highlighter import highlight
from .editor import CodeEditor
from .syntax import build_parser, parse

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

def create_env(with_interpreter: bool = False):
    """Return ``(parser, program)``; ``program`` is None unless asked for."""
    return build_parser(), Program() if with_interpreter else None


def run_source(
    source: str,
    path: str | Path | None = None,
    program: Program | None = None,
    show_ast: bool = False,
    directory: Path | None = None,
) -> Program:
    """Parse and run ``source``. Raises ``PKError`` on any error.

    ``path`` is the name shown in error messages. ``use "./x"`` looks next to the
    file at ``path``, or in ``directory`` when that is given (the test runner
    shows short names, so it has to say where the file really is).
    """
    program = program or Program()
    shown = None if path is None else str(path)
    program.source = source
    program.source_path = shown
    if directory is not None:
        program.source_dir = Path(directory)
    elif shown is not None and Path(shown).is_file():
        program.source_dir = Path(shown).resolve().parent
    try:
        ast = parse(source, shown)
        if show_ast: print(ast)
        if "-benchmark" in sys.argv:
            old = time.perf_counter()
            program.run(ast)
            print(f"\x1b[1;39m[\x1b[94mDEBUG\x1b[39m] Took \x1b[93m{time.perf_counter()-old:.6f}s\x1b[39m to run.\x1b[0m")
        else:
            program.run(ast)
    except RecursionError:
        raise PKError(
            "RecursionError",
            "Maximum recursion depth exceeded",
            source=source,
            source_path=shown,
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
    program = Program()  # one program for the whole session, so names persist
    ed = CodeEditor()
    while True:
        try:
            source = ed.read()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        try:
            run_source(source, None, program)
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

def show_color() -> None:
    print(
        highlight(Path(sys.argv[1]).read_text().replace("\t", "  "))
    )

def test_cases() -> list[Path]:
    """Every test program. Files and folders starting with ``_`` are helpers
    for the tests (modules they ``use``), not tests themselves."""
    return sorted(
        case
        for case in tests_dir.rglob("*.pk")
        if not any(part.startswith("_") for part in case.relative_to(tests_dir).parts)
    )


def run_tests() -> None:
    """Run every ``tests/**/*.pk`` and compare its output to ``*.expected``."""
    overwrite = "-overwrite" in sys.argv
    
    sys.setrecursionlimit(RECURSION_LIMIT)
    # Errors inside a module name its file relative to the working directory,
    # so run from the project root to make that the same everywhere.
    os.chdir(package_dir.parent.parent)
    cases = test_cases()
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
        actual = run_and_capture(case.read_text(), name, directory=case.parent)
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

    total = len(cases)
    if not overwrite:
        lua_total, lua_failed = run_lua_tests(cases)
        total += lua_total
        failed += lua_failed

    print(f"\n{total - failed}/{total} passed")
    sys.exit(1 if failed else 0)


# ------------------------------------------------------------------- compiling


def lua_runner():
    """Something that runs Lua source and returns what it printed, or None.

    Uses the ``lupa`` package if it is installed, otherwise a ``lua`` program on
    the PATH. (Pickles itself needs neither: they are only for testing the Lua
    target.)
    """
    try:
        from lupa import LuaRuntime
    except ImportError:
        LuaRuntime = None

    if LuaRuntime is not None:
        def run_with_lupa(code: str) -> str:
            printed: list[str] = []
            lua = LuaRuntime()
            lua.globals()["__pk_write"] = printed.append  # see lua_runtime.lua
            lua.execute(code)
            return "".join(printed)
        return run_with_lupa

    import shutil
    import subprocess
    import tempfile

    program = next((p for name in ("lua", "lua5.4", "lua5.3") if (p := shutil.which(name))), None)
    if program is None:
        return None

    def run_with_program(code: str) -> str:
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "program.lua"
            file.write_text(code, encoding="utf-8")
            done = subprocess.run([program, str(file)], capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            raise RuntimeError(done.stderr.strip())
        return done.stdout

    return run_with_program


def run_lua_tests(cases: list[Path]) -> tuple[int, int]:
    """Compile every program that runs without error and check Lua prints the same.

    Returns ``(how many ran, how many failed)``. Programs that use things the
    Lua target does not support (modules, Python interop) are skipped.
    """
    from .compilers import CompileError, compile_source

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
            code = compile_source(case.read_text(), "lua", str(name))
        except CompileError:
            print(f"[skip]  lua  {name}")
            continue
        total += 1
        expected = case.with_suffix(".expected").read_text()
        try:
            actual = run(code)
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


def compile_main() -> None:
    """``compile file.pk -target lua [-o out.lua]``; ``compile -targets`` lists targets."""
    from .compilers import available, compile_source

    args = sys.argv[1:]
    if "-targets" in args:
        for name, cls in available().items():
            print(f"{name:<8} {cls.extension:<6} {cls.description}")
        return

    def option(flag: str) -> str | None:
        if flag in args:
            at = args.index(flag)
            if at + 1 < len(args):
                value = args[at + 1]
                del args[at : at + 2]
                return value
            print(f"{flag} needs a value", file=sys.stderr)
            sys.exit(2)
        return None

    target, output = option("-target"), option("-o")
    if len(args) != 1 or target is None:
        print("usage: compile file.pk -target <name> [-o output]   (compile -targets lists them)",
              file=sys.stderr)
        sys.exit(2)

    path = Path(args[0])
    try:
        code = compile_source(path.read_text(), target, str(path))
    except KeyError as error:
        print(error.args[0], file=sys.stderr)
        sys.exit(2)
    except PKError as error:
        print(error.format(), file=sys.stderr)
        sys.exit(1)
    except OSError as error:
        print(f"Cannot read {path}: {error.strerror}", file=sys.stderr)
        sys.exit(2)

    if output is None or output == "-":
        print(code, end="")
    else:
        Path(output).write_text(code, encoding="utf-8")
        print(f"wrote {output}", file=sys.stderr)
