"""The ``pickles`` command line: one program, a few commands.

    pickles                       start the REPL
    pickles program.pk            run a file (short for `pickles run program.pk`)
    pickles run | compile | test | highlight ...

To add a command, write a function in ``commands.py`` and register it in
``build_cli`` below.
"""

from __future__ import annotations

import argparse
import sys
from importlib import metadata
from pathlib import Path

from ..compilers import available
from ..project import DEFAULT_TARGET
from .commands import compile_command, highlight_command, run_command
from .formatter import PicklesParser
from .projects import (
    add_command, build_command, check_command, clean_command, info_command,
    init_command, new_command, remove_command,
)
from .testing import RUNNERS, test_command

DESCRIPTION = "Pickles: a small, statically-typed scripting language."
DEFAULT_TARGET = "lua"


def parse_targets(text: str) -> list[str]:
    if text == "none":
        return []
    names = [name.strip() for name in text.split(",") if name.strip()]
    unknown = [name for name in names if name not in RUNNERS]
    if unknown:
        raise argparse.ArgumentTypeError(f"no runner for {', '.join(unknown)} (have: {', '.join(RUNNERS)})")
    return names


def version() -> str:
    try:
        return metadata.version("pickles")
    except metadata.PackageNotFoundError:
        return "unknown"


def build_cli() -> PicklesParser:
    parser = PicklesParser(
        prog="pickles",
        description=DESCRIPTION,
        usage="pickles [command] [options]",
        epilog=(
            "EXAMPLES\n"
            "  pickles                                  start the REPL\n"
            "  pickles hello.pk                         run a program\n"
            "  pickles compile hello.pk -o hello.lua    translate it to Lua\n"
            "  pickles new app                          start a project (then: cd app && pickles run)\n"
            "  pickles test lua                         run the tests with 'lua' in their name\n"
            "\n"
            "Run `pickles <command> --help` for the options of a command."
        ),
    )
    parser.add_argument("-V", "--version", action="version", version=f"pickles {version()}",
                        help="Show the version and exit")
    commands = parser.add_subparsers(
        title="Commands", dest="command", metavar="<command>", parser_class=PicklesParser
    )

    # ------------------------------------------------------------------- run
    run = commands.add_parser(
        "run",
        prog="pickles run",
        help="Run a program, or start the REPL when no file is given",
        description="Run a pickles program, or start the REPL when no file is given.",
        usage="pickles run [options] [file] [args ...]",
    )
    run.add_argument("file", nargs="?", metavar="file",
                     help="The program to run (none: the project's program, or the REPL outside a project)")
    run.add_argument("args", nargs=argparse.REMAINDER, metavar="args",
                     help="Passed on to the program (sys.argv)")
    run.add_argument("-b", "--benchmark", action="store_true", help="Print how long the program took")
    run.add_argument("--show-ast", action="store_true", help="Print the parse tree before running")
    run.set_defaults(parser=run, handler=run_command)

    # --------------------------------------------------------------- compile
    targets = available()
    compile_ = commands.add_parser(
        "compile",
        prog="pickles compile",
        help="Translate a program to another language",
        description=(
            "Translate a pickles program to another language.\n"
            "A program that uses modules becomes several files, all written next to the output."
        ),
        usage="pickles compile [options] file",
    )
    compile_.add_argument("file", nargs="?", metavar="file", help="The program to compile")
    compile_.add_argument("-t", "--target", default=DEFAULT_TARGET, choices=list(targets),
                          metavar="name", help="What to compile to; --list-targets shows them")
    compile_.add_argument("-o", "--output", metavar="path",
                          help="Where to write the result ('-' or no -o: print it)")
    compile_.add_argument("--list-targets", action="store_true", help="List the compile targets and exit")
    compile_.set_defaults(parser=compile_, handler=compile_command)

    # ------------------------------------------------------------------ test
    test = commands.add_parser(
        "test",
        prog="pickles test",
        help="Run the test programs and compare their output",
        description=(
            "Run src/tests/**/*.pk and compare each program's output with its .expected file.\n"
            "Programs that run without error are also compiled (to Lua and Go) and must print the same."
        ),
        usage="pickles test [options] [name ...]",
    )
    test.add_argument("names", nargs="*", metavar="name",
                      help="Only run tests whose path contains one of these")
    test.add_argument("--overwrite", action="store_true",
                      help="Rewrite the .expected files from the current output")
    test.add_argument(
        "--targets", metavar="list", type=parse_targets, default=list(RUNNERS),
        help="Compiled targets to compare with the interpreter, e.g. lua,go ('none' for none)",
    )
    test.set_defaults(parser=test, handler=test_command)

    # ------------------------------------------------------------- highlight
    highlight = commands.add_parser(
        "highlight",
        prog="pickles highlight",
        help="Print a file with syntax colouring",
        description="Print a pickles file with syntax colouring (the colours errors and the REPL use).",
        usage="pickles highlight file",
    )
    highlight.add_argument("file", metavar="file", help="The file to show")
    highlight.set_defaults(parser=highlight, handler=highlight_command)

    add_project_commands(commands)
    return parser


def add_project_commands(commands) -> None:
    """new, init, build, check, clean, add, remove, info: see projects.py."""
    targets = list(available())

    def command(name, help, handler, usage=None, **kwargs):
        sub = commands.add_parser(
            name, prog=f"pickles {name}", help=help, description=help + ".",
            usage=usage or f"pickles {name} [options]", **kwargs,
        )
        sub.set_defaults(parser=sub, handler=handler)
        return sub

    target_help = f"What to compile to (default: from pickles.toml); one of {', '.join(targets)}"

    new = command("new", "Create a project in a new folder", new_command, "pickles new [options] name")
    new.add_argument("name", metavar="name", help="Folder to create; also the project's name")
    new.add_argument("--lib", action="store_true", help="A library (no program) for other projects to use")
    new.add_argument("-t", "--target", default=DEFAULT_TARGET, metavar="name", help="Default compile target")

    init = command("init", "Make the current folder a project", init_command)
    init.add_argument("name", nargs="?", metavar="name", help="Project name (default: the folder's name)")
    init.add_argument("--lib", action="store_true", help="A library (no program)")
    init.add_argument("-t", "--target", default=DEFAULT_TARGET, metavar="name", help="Default compile target")

    build = command("build", "Compile the project for its target", build_command)
    build.add_argument("-t", "--target", metavar="name", help=target_help)
    build.add_argument("--source-only", action="store_true", help="For Go: write the sources, skip `go build`")

    check = command("check", "Check every source file without running anything", check_command)
    check.add_argument("-t", "--target", metavar="name", help=target_help)

    command("clean", "Delete the build folder", clean_command)

    add = command("add", "Add a dependency on another project", add_command, "pickles add [options] path")
    add.add_argument("path", metavar="path", help="Folder of the project to depend on")
    add.add_argument("-n", "--name", metavar="name", help="Name to load it by (default: its folder name)")

    remove = command("remove", "Remove a dependency", remove_command, "pickles remove name")
    remove.add_argument("name", metavar="name", help="The dependency to remove")

    command("info", "Show the current project", info_command)


def expand_shorthand(argv: list[str], commands: set[str]) -> list[str]:
    """``pickles [options] file.pk ...`` means ``pickles run [options] file.pk ...``."""
    if not argv or argv[0] in commands or argv[0] in ("-h", "--help", "-V", "--version"):
        return argv
    first = next((a for a in argv if not a.startswith("-")), None)
    if first is not None and first not in commands and (first.endswith(".pk") or Path(first).is_file()):
        return ["run", *argv]
    return argv


def main(argv: list[str] | None = None) -> None:
    parser = build_cli()
    commands = set(next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices)
    argv = expand_shorthand(sys.argv[1:] if argv is None else argv, commands)
    args = parser.parse_args(argv)
    if args.command is None:  # a bare `pickles`
        args = parser.parse_args(["run"])
    args.handler(args)
