"""What each command does: run, the REPL, compile, highlight."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from ..compilers import available, compile_bundle
from ..editor import CodeEditor
from ..errors import PKError
from ..highlighter import highlight
from ..interpreter import Program
from ..syntax import build_parser, parse

# Every pickles call uses a number of Python frames, so deep recursion in a
# pickles program needs more headroom than Python's default.
RECURSION_LIMIT = 20_000


def create_env(with_interpreter: bool = False):
    """Return ``(parser, program)``; ``program`` is None unless asked for."""
    return build_parser(), Program() if with_interpreter else None


def run_source(
    source: str,
    path: str | Path | None = None,
    program: Program | None = None,
    show_ast: bool = False,
    directory: Path | None = None,
    benchmark: bool = False,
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
        if show_ast:
            print(ast)
        started = time.perf_counter()
        program.run(ast)
        if benchmark:
            took = time.perf_counter() - started
            print(f"\x1b[1;39m[\x1b[94mDEBUG\x1b[39m] Took \x1b[93m{took:.6f}s\x1b[39m to run.\x1b[0m")
    except RecursionError:
        raise PKError(
            "RecursionError",
            "Maximum recursion depth exceeded",
            source=source,
            source_path=shown,
        ) from None
    return program


def fail(message: str, code: int = 1) -> None:
    print(message, file=sys.stderr)
    sys.exit(code)


def read_program(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as error:
        fail(f"Cannot read {path}: {error.strerror}", 2)
    except UnicodeDecodeError:
        fail(f"{path} is not a UTF-8 text file", 2)


def run_file(
    path: str | Path,
    args: list[str] | None = None,
    show_ast: bool = False,
    benchmark: bool = False,
) -> None:
    sys.setrecursionlimit(RECURSION_LIMIT)
    sys.argv = [str(path), *(args or [])]  # what `use "sys"` shows as sys.argv
    try:
        run_source(read_program(str(path)), path, show_ast=show_ast, benchmark=benchmark)
    except PKError as error:
        fail(error.format())


def repl() -> None:
    sys.setrecursionlimit(RECURSION_LIMIT)
    program = Program()  # one program for the whole session, so names persist
    editor = CodeEditor()
    while True:
        try:
            source = editor.read()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        try:
            run_source(source, None, program)
        except PKError as error:
            print(error.format())


def run_command(args) -> None:
    if args.file is not None:
        run_file(args.file, args.args, args.show_ast, args.benchmark)
        return
    from ..project import ProjectError, find_project

    try:
        project = find_project(Path.cwd())  # inside a project, `pickles run` runs its program
    except ProjectError as error:
        fail(f"[ProjectError]: {error.message}")
    if project is not None and project.entry is not None:
        run_file(project.entry, args.args, args.show_ast, args.benchmark)
    else:
        repl()


def compile_command(args) -> None:
    if args.list_targets:
        for name, cls in available().items():
            print(f"{name:<10}{cls.extension:<7}{cls.description}")
        return
    if args.file is None:
        args.parser.error("compile needs a file to compile (or --list-targets)")

    sys.setrecursionlimit(RECURSION_LIMIT)
    try:
        bundle = compile_bundle(read_program(args.file), args.target, args.file)
    except PKError as error:
        fail(error.format())

    if args.output in (None, "-"):
        if bundle.files:
            args.parser.error(
                f"this program uses modules, so it compiles to {len(bundle.files) + 1} files: "
                f"choose where to write them with -o, e.g.  -o build/main{available()[args.target].extension}"
            )
        print(bundle.main, end="")
        return

    output = Path(args.output)
    written = {output: bundle.main}
    written.update({output.parent / name: text for name, text in bundle.files.items()})
    for path, text in written.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path}", file=sys.stderr)


def highlight_command(args) -> None:
    print(highlight(read_program(args.file).replace("\t", "  ")))
