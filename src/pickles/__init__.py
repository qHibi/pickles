"""Pickles: a small, statically-typed scripting language."""

from .cli import compile_main, create_env, main, run_file, run_source, run_tests, show_color
from .errors import PKError
from .interpreter import Program

__all__ = [
    "PKError",
    "compile_main",
    "Program",
    "create_env",
    "main",
    "run_file",
    "run_source",
    "run_tests",
    "show_color"
]
