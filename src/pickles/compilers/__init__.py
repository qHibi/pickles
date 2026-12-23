"""Compiler targets: translate a pickles program into another language.

Every module in this package (other than ``base``) is imported on start-up and
registers the compiler it defines, so adding a target is just adding a file.
See ``base.py`` for how to write one.
"""

import importlib
import pkgutil

from .base import CompileError, Compiler, Emitter, Output, Session, available, get_compiler, register

for _module in pkgutil.iter_modules(__path__):
    if _module.name != "base" and not _module.name.startswith("_"):
        importlib.import_module(f"{__name__}.{_module.name}")


def compile_source(source: str, target: str, path: str | None = None) -> str:
    """Compile pickles ``source`` for ``target`` (a name from ``available()``)."""
    return get_compiler(target).compile_source(source, path)


def compile_bundle(
    source: str, target: str, path: str | None = None, directory=None, program_name: str | None = None
) -> Output:
    """Like ``compile_source``, but also returns the modules the program uses."""
    return get_compiler(target).compile_bundle(source, path, directory, program_name)


__all__ = [
    "CompileError",
    "Compiler",
    "Emitter",
    "Output",
    "Session",
    "available",
    "compile_bundle",
    "compile_source",
    "get_compiler",
    "register",
]
