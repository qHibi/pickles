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
from .commands import compile_command, highlight_command, run_command
from .formatter import PicklesParser
from .testing import test_command

DESCRIPTION = "Pickles: a small, statically-typed scripting language."
DEFAULT_TARGET = "lua"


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
    run.add_argument("file", nargs="?", metavar="file", help="The program to run")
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
            "Programs that run without error are also compiled to Lua and must print the same."
        ),
        usage="pickles test [options] [name ...]",
    )
    test.add_argument("names", nargs="*", metavar="name",
                      help="Only run tests whose path contains one of these")
    test.add_argument("--overwrite", action="store_true",
                      help="Rewrite the .expected files from the current output")
    test.add_argument("--no-lua", dest="lua", action="store_false", help="Skip the Lua comparison")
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

    return parser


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
