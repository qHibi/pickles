"""How ``pickles --help`` looks, and how command-line mistakes are reported.

``PicklesFormatter`` lays help out in plain text (so columns line up) and then
colours it. ``PicklesParser`` reports mistakes the way the language reports its
own errors: ``[ArgumentError]: message`` with a hint underneath.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys

BOLD, DIM, RESET = "\x1b[1m", "\x1b[2m", "\x1b[0m"
CYAN, GREEN, YELLOW, RED = "\x1b[1;96m", "\x1b[92m", "\x1b[93m", "\x1b[1;31m"


def use_color(stream) -> bool:
    """Colour only for a terminal, and honour NO_COLOR / FORCE_COLOR."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return stream.isatty()


class PicklesFormatter(argparse.RawDescriptionHelpFormatter):
    """Sections in capitals, aligned columns, coloured flags and command names."""

    def __init__(self, prog: str, **kwargs):
        width = min(shutil.get_terminal_size((100, 24)).columns, 100) - 2
        super().__init__(prog, indent_increment=2, max_help_position=26, width=width, **kwargs)

    # -- layout ----------------------------------------------------------------

    def _format_usage(self, usage, actions, groups, prefix):
        text = super()._format_usage(usage, actions, groups, "")
        body = text.strip("\n").replace("\n", "\n  ")
        return f"USAGE\n  {body}\n\n"

    def start_section(self, heading):
        super().start_section(heading.upper() if heading else heading)

    def _format_action(self, action):
        if isinstance(action, argparse._SubParsersAction):
            # list the commands directly, without the "<command>" line above them
            return "".join(self._format_action(sub) for sub in action._get_subactions())
        return super()._format_action(action)

    def _get_help_string(self, action):
        text = action.help or ""
        shown = action.default not in (None, False, argparse.SUPPRESS, [])
        if "%(default)" not in text and shown and action.option_strings and action.nargs != 0:
            text += " (default: %(default)s)"
        return text

    # -- colour, applied to the finished text --------------------------------------

    def format_help(self) -> str:
        text = re.sub(r"^([A-Z][A-Z ]*):$", r"\1", super().format_help(), flags=re.M)
        return _colorize(text) if use_color(sys.stdout) else text


_HEADING = re.compile(r"^[A-Z][A-Z ]*$")
_FLAG = re.compile(r"(?<![\w-])(-{1,2}[A-Za-z][\w-]*)")
_ROW = re.compile(r"^(  )([a-z][\w-]*)(?=\s{2,})")


def _colorize(text: str) -> str:
    out = []
    section = ""
    for line in text.split("\n"):
        if _HEADING.match(line):
            section = line
            out.append(f"{CYAN}{line}{RESET}")
            continue
        if section == "USAGE":
            line = _FLAG.sub(lambda m: f"{CYAN}{m.group(1)}{RESET}", line)
            line = re.sub(r"^(  )(pickles(?: [a-z]+)?)", rf"\1{BOLD}\2{RESET}", line)
        elif section in ("COMMANDS", "ARGUMENTS"):
            line = _ROW.sub(lambda m: f"{m.group(1)}{GREEN}{m.group(2)}{RESET}", line)
        else:
            line = _FLAG.sub(lambda m: f"{CYAN}{m.group(1)}{RESET}", line)
        out.append(line)
    return "\n".join(out)


class PicklesParser(argparse.ArgumentParser):
    """An ArgumentParser that uses ``PicklesFormatter`` and reports errors in our style."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", PicklesFormatter)
        kwargs.setdefault("add_help", False)  # we add -h ourselves, with our own wording
        kwargs.setdefault("suggest_on_error", True)
        kwargs.setdefault("color", False)  # Python's own help colours; ours are below
        super().__init__(*args, **kwargs)
        self._positionals.title = "Arguments"
        self._optionals.title = "Options"
        self.add_argument("-h", "--help", action="help", help="Show this help and exit")

    def add_subparsers(self, **kwargs):
        kwargs.setdefault("parser_class", PicklesParser)
        return super().add_subparsers(**kwargs)

    def error(self, message: str):
        color = use_color(sys.stderr)
        name, bold, reset, cyan = (RED, BOLD, RESET, CYAN) if color else ("", "", "", "")
        print(f"[{name}ArgumentError{reset}]{bold}: {message}{reset}", file=sys.stderr)
        print(f" {cyan}= hint{reset}{bold}: run `{self.prog} --help` to see what is allowed.{reset}",
              file=sys.stderr)
        sys.exit(2)
