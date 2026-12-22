"""What every compiler target shares: the base class, the registry, the emitter.

To add a target, drop a module in this folder that defines a ``Compiler``
subclass and decorates it with ``@register``. Nothing else needs editing:
``compilers/__init__.py`` imports every module here, so the new target shows up
in ``compile -targets`` and works with ``compile file.pk -target <name>``.

    from .base import Compiler, register

    @register
    class MyTarget(Compiler):
        name = "mytarget"            # what goes after -target
        extension = ".my"            # extension of the file it writes
        description = "One line for `compile -targets`"

        def compile(self, tree):     # parse tree in, program text out
            ...

A compiler walks the tree with ``self.statement(node)`` and
``self.expression(node)``, which call ``stmt_<rule>`` / ``expr_<rule>`` methods
(the rule names are the ones in grammar.lark). Anything the target cannot
express should go through ``self.unsupported(node, ...)`` so the programmer gets
an error pointing at their code, not a crash inside the compiler.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager

from lark import Token, Tree

from ..errors import PKError, did_you_mean
from ..syntax import parse


class CompileError(PKError):
    """The program is valid pickles, but this target cannot express it."""


class Emitter:
    """Collects output lines and keeps track of indentation."""

    def __init__(self, indent: str = "  "):
        self.lines: list[str] = []
        self.unit = indent
        self.level = 0

    def line(self, text: str = "") -> None:
        self.lines.append(f"{self.unit * self.level}{text}" if text else "")

    @contextmanager
    def indented(self) -> Iterator[None]:
        self.level += 1
        try:
            yield
        finally:
            self.level -= 1

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


class Compiler(ABC):
    """Turns a parsed pickles program into source code for another language."""

    name: str = ""         # the value of -target
    extension: str = ""    # including the dot
    description: str = ""

    def __init__(self, source: str = "", path: str | None = None):
        self.source = source
        self.path = path

    # ------------------------------------------------------------- the target

    @abstractmethod
    def compile(self, tree: Tree) -> str:
        """Return the translated program."""

    # ------------------------------------------------------------ tree walking

    def statement(self, node: Tree) -> None:
        handler = getattr(self, f"stmt_{node.data}", None)
        if handler is None:
            raise self.unsupported(node, f"'{node.data}' statements")
        handler(node)

    def expression(self, node: Tree | Token) -> str:
        if isinstance(node, Token):
            handler = getattr(self, f"token_{node.type}", None)
            what = f"{node.type} values"
        else:
            handler = getattr(self, f"expr_{node.data}", None)
            what = f"'{node.data}' expressions"
        if handler is None:
            raise self.unsupported(node, what)
        return handler(node)

    # ------------------------------------------------------------------ errors

    def error(self, node: Tree | Token, message: str, hint: str | None = None) -> CompileError:
        return CompileError.at(node, "CompileError", message, self.source, self.path, hint)

    def unsupported(self, node: Tree | Token, what: str, hint: str | None = None) -> CompileError:
        return self.error(
            node,
            f"The {self.name} target does not support {what}",
            hint or f"Run this program with the interpreter instead:  uv run main {self.path or 'file.pk'}",
        )

    # --------------------------------------------------------------- shortcuts

    @classmethod
    def compile_source(cls, source: str, path: str | None = None) -> str:
        return cls(source, path).compile(parse(source, path))


# ------------------------------------------------------------------- registry

_targets: dict[str, type[Compiler]] = {}


def register(cls: type[Compiler]) -> type[Compiler]:
    """Class decorator: make a compiler available under ``cls.name``."""
    if not cls.name or not cls.extension:
        raise TypeError(f"{cls.__name__} must set `name` and `extension`")
    if cls.name in _targets:
        raise ValueError(f"there is already a compiler target called {cls.name!r}")
    _targets[cls.name] = cls
    return cls


def available() -> dict[str, type[Compiler]]:
    return dict(sorted(_targets.items()))


def get_compiler(name: str) -> type[Compiler]:
    try:
        return _targets[name]
    except KeyError:
        hint = did_you_mean(name, _targets, "`") or f"Available targets: {', '.join(sorted(_targets))}."
        raise KeyError(f"Unknown compiler target {name!r}. {hint}") from None
