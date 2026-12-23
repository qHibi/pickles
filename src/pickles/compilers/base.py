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

import re
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from lark import Token, Tree

from ..errors import Fault, PKError, did_you_mean
from ..modules import SUFFIX, binding_name, display_path, resolve_module
from ..interpreter import decode_string
from ..syntax import keywords, parse


class CompileError(PKError):
    """The program is valid pickles, but this target cannot express it."""


@dataclass
class Output:
    """What compiling a program produces.

    ``main`` is the text of the program itself. ``files`` holds everything else
    the program needs to run (compiled modules, a runtime), keyed by path
    relative to the folder ``main`` is written to.
    """

    main: str
    files: dict[str, str] = field(default_factory=dict)


class Session:
    """State shared by every file compiled for one program."""

    def __init__(self, target: str, root: Path, name: str = "program"):
        self.target = target
        self.root = root                    # the folder of the main file
        self.name = name                    # what to call the program (a Go module, say)
        self.loading: list[Path] = []       # modules being compiled right now
        self.units: dict[Path, str] = {}    # compiled module -> the file it went to
        self.files: dict[str, str] = {}     # every extra output file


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
    main_name: str = ""    # file name for a program's main file in a project build ("" = <name><extension>)

    def __init__(
        self,
        source: str = "",
        path: str | None = None,
        directory: Path | str | None = None,
        session: Session | None = None,
        program_name: str | None = None,
    ):
        """``directory`` is where ``use "./x"`` looks (default: next to ``path``)."""
        self.source = source
        self.path = path
        if directory is not None:
            self.directory = Path(directory).resolve()
        elif path is not None and Path(path).is_file():
            self.directory = Path(path).resolve().parent
        else:
            self.directory = Path.cwd()
        self.session = session or Session(self.name, self.directory, program_name or _default_name(path))

    # ------------------------------------------------------------- the target

    @abstractmethod
    def compile(self, tree: Tree) -> str:
        """Return the translated program."""

    # ----------------------------------------------------------------- modules
    #
    # A target that can express `use` overrides these two and calls
    # `import_module(node, spec)` from its `stmt_use_stmt`.

    def compile_module(self, tree: Tree, path: Path) -> str:
        """Translate the module at ``path`` (its tree is ``tree``) to a file's text."""
        raise NotImplementedError

    def module_file(self, path: Path) -> str:
        """Where, relative to the output folder, the module at ``path`` is written."""
        raise NotImplementedError

    def import_module(self, node: Tree, spec: str) -> Path:
        """Find, compile (once) and record the module named ``spec``; return its path."""
        session = self.session
        try:
            path = resolve_module(spec, self.directory)
            if path in session.loading:
                cycle = [*session.loading[session.loading.index(path):], path]
                raise Fault(
                    "ImportError",
                    "Circular import: " + " -> ".join(p.name for p in cycle),
                    "Two modules cannot use each other. Move what they share into a third "
                    "module that both of them use.",
                )
        except Fault as fault:
            raise CompileError.at(
                node, fault.error_name, fault.message, self.source, self.path, fault.hint
            ) from None
        if path in session.units:
            return path

        shown = display_path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise self.error(node, f"Cannot read {shown}: {error}") from None
        tree = parse(text, shown, self.name)  # a syntax error here names the module's file

        filename = self.module_file(path)
        session.units[path] = filename  # known before it is compiled, so it can name itself
        session.loading.append(path)
        try:
            unit = type(self)(text, shown, directory=path.parent, session=session)
            code = unit.compile_module(tree, path)
        finally:
            session.loading.pop()
        session.files[filename] = code
        return path

    def use_binding(self, node: Tree) -> str:
        """The name ``use "x" as name;`` gives the module (checked like the interpreter does)."""
        spec_token, alias = node.children
        spec = decode_string(spec_token)
        name = str(alias) if alias is not None else binding_name(spec)
        if not name.isidentifier() or name in keywords():
            raise self.error(
                node,
                f"{name!r} cannot be used as a name",
                f'Choose a name for the module yourself:  use "{spec}" as my_module;',
            )
        return name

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
    def compile_bundle(
        cls,
        source: str,
        path: str | None = None,
        directory: Path | str | None = None,
        program_name: str | None = None,
    ) -> Output:
        """Compile a program and everything it ``use``s."""
        compiler = cls(source, path, directory, program_name=program_name)
        main = compiler.compile(parse(source, path, cls.name))
        return Output(main, compiler.session.files)

    @classmethod
    def compile_source(cls, source: str, path: str | None = None) -> str:
        """Just the program's own text (see ``compile_bundle`` for its modules)."""
        return cls.compile_bundle(source, path).main


def _default_name(path: str | None) -> str:
    stem = re.sub(r"[^A-Za-z0-9_]", "_", Path(path).stem) if path else ""
    return stem or "program"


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
