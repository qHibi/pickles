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


def _write_bundle(bundle, root: Path, main_name: str) -> None:
    for name, text in {main_name: bundle.main, **bundle.files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def lua_runner():
    """Something that runs a compiled Lua program and returns what it printed, or None.

    Uses the ``lupa`` package if it is installed, otherwise a ``lua`` program on
    the PATH. The program is an ``Output``: its files are written to a temporary
    folder so ``require`` finds the modules.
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
            _write_bundle(bundle, root, "main.lua")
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


def go_runner():
    """Runs a compiled Go program with ``go run``, or None when there is no Go."""
    import shutil
    import subprocess
    import tempfile

    go = shutil.which("go")
    if go is None:
        return None

    def run(bundle) -> str:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _write_bundle(bundle, root, "main.go")
            done = subprocess.run(
                [go, "run", "."], cwd=root, capture_output=True, text=True, timeout=300,
                env={**os.environ, "GOFLAGS": "-mod=mod", "GOTOOLCHAIN": "local"},
            )
            if done.returncode != 0:
                raise RuntimeError(done.stderr.strip())
            return done.stdout

    return run


# compiled targets the test runner can run, and how: name -> function giving a runner (or None)
RUNNERS = {"lua": lua_runner, "go": go_runner}


def run_compiled_tests(cases: list[Path], target: str) -> tuple[int, int]:
    """Compile every program that runs without error and check ``target`` prints the same.

    Returns ``(how many ran, how many failed)``. Programs that use things the
    target does not support (Python interop) are skipped.
    """
    from ..compilers import CompileError, compile_bundle

    run = RUNNERS[target]()
    if run is None:
        print(f"\n[skip] {target} tests: nothing here can run {target} programs")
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
            bundle = compile_bundle(case.read_text(), target, str(name), directory=case.parent)
        except CompileError:
            print(f"[skip]  {target:<4} {name}")
            continue
        total += 1
        expected = case.with_suffix(".expected").read_text()
        try:
            actual = run(bundle)
        except Exception as error:  # a runtime error or crash in the compiled program
            actual = f"{type(error).__name__}: {error}\n"
        if actual == expected:
            print(f"{ok}    {target:<4} {name}", end="\x1b[0m\n")
            continue
        failed += 1
        print(f"{fail}  {target:<4} {name}", end="\x1b[0m\n")
        print("\n".join(color_unified_diff(
            expected.splitlines(), actual.splitlines(), "interpreter", target, lineterm=""
        )))
    return total, failed


def run_project_tests() -> tuple[int, int]:
    """Try the project commands (new, add, build, check, clean, ...) in a temporary folder."""
    import tempfile
    from contextlib import redirect_stderr

    from .app import main

    ok   = "\x1b[1m[\x1b[92mok\x1b[39m]"
    fail = "\x1b[1m[\x1b[91mFAIL\x1b[39m]"

    def pickles(*argv: str) -> int:
        """Run ``pickles <argv>``; returns its exit status."""
        sink = io.StringIO()
        with redirect_stdout(sink), redirect_stderr(sink):
            try:
                main(list(argv))
            except SystemExit as stop:
                return stop.code or 0
        return 0

    results: list[tuple[str, bool]] = []
    start = Path.cwd()
    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        try:
            results.append(("new creates a program project", pickles("new", "demo") == 0
                            and Path("demo/pickles.toml").is_file() and Path("demo/src/main.pk").is_file()))
            results.append(("new refuses a folder that exists", pickles("new", "demo") != 0))
            results.append(("new refuses a bad name", pickles("new", "bad name") != 0))
            results.append(("new --lib creates a library", pickles("new", "--lib", "util") == 0
                            and Path("util/src/lib.pk").is_file()))
            os.chdir("demo")
            results.append(("add records a dependency", pickles("add", "../util") == 0
                            and "util = { path = \"../util\" }" in Path("pickles.toml").read_text()))
            Path("src/main.pk").write_text('use "util";\nprint(util.greet("x"));\n')
            results.append(("check passes", pickles("check") == 0))
            results.append(("build (lua) writes the program and its modules", pickles("build") == 0
                            and Path("build/lua/demo.lua").is_file()
                            and Path("build/lua/pickles_runtime.lua").is_file()))
            results.append(("build (go) writes a go module", pickles("build", "-t", "go", "--source-only") == 0
                            and Path("build/go/main.go").is_file() and Path("build/go/go.mod").is_file()
                            and Path("build/go/pk/pk.go").is_file()))
            results.append(("build rejects an unknown target", pickles("build", "-t", "cobol") != 0))
            results.append(("clean removes the build folder", pickles("clean") == 0 and not Path("build").exists()))
            Path("src/broken.pk").write_text("x = ;\n")
            results.append(("check reports a syntax error", pickles("check") != 0))
            Path("src/broken.pk").unlink()
            results.append(("remove drops a dependency", pickles("remove", "util") == 0
                            and "util = " not in Path("pickles.toml").read_text()))
            results.append(("check fails once the dependency is gone", pickles("check") != 0))
            os.chdir("..")
            results.append(("build outside a project fails", pickles("build") != 0))
        finally:
            os.chdir(start)

    print()
    failed = 0
    for name, passed in results:
        failed += not passed
        print(f"{ok if passed else fail}  project: {name}", end="\x1b[0m\n")
    return len(results), failed


def test_command(args) -> None:
    """Run the tests; ``args`` has ``names``, ``overwrite`` and ``targets``."""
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
    if not args.overwrite:
        for target in args.targets:
            ran, bad = run_compiled_tests(cases, target)
            total += ran
            failed += bad

    if not args.overwrite and not args.names:
        ran, bad = run_project_tests()
        total += ran
        failed += bad

    print(f"\n{total - failed}/{total} passed")
    sys.exit(1 if failed else 0)
