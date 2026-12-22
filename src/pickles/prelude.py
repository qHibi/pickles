"""Functions that exist in every pickles program."""

from __future__ import annotations

from .environment import Environment
from .errors import Fault
from .interop import import_python
from .objects import Builtin
from .values import List, Null, Number, PKObject, Range, Str

def _print(*args: PKObject) -> PKObject:
    print(" ".join(arg.display() for arg in args))
    return Null()


def _str(value: PKObject) -> PKObject:
    return Str(value.display())


def _len(value: PKObject) -> PKObject:
    return Number("i32", value.length())


def _range(*args: PKObject) -> PKObject:
    numbers = []
    for arg in args:
        if not isinstance(arg, Number):
            raise Fault(
                "TypeError", f"range() takes numbers, got {arg.type_label()!r}"
            )
        numbers.append(arg.value)
    if len(numbers) == 1:
        return Range(0, numbers[0])
    return Range(*numbers)


def _expect_list(value: PKObject, fn_name: str) -> List:
    if not isinstance(value, List):
        raise Fault(
            "TypeError", f"{fn_name}() takes a list, got {value.type_label()!r}"
        )
    return value


def _push(xs: PKObject, value: PKObject) -> PKObject:
    _expect_list(xs, "push").items.append(value)
    return Null()


def _pop(xs: PKObject) -> PKObject:
    items = _expect_list(xs, "pop").items
    if not items:
        raise Fault("IndexError", "pop() from an empty list")
    return items.pop()

def _import(name: PKObject) -> PKObject:
    """``__import__("math")``: load a Python module (see interop.py)."""
    if not isinstance(name, Str):
        raise Fault(
            "TypeError", f"__import__ takes a module name (str), got {name.type_label()!r}"
        )
    return import_python(name.value)


BUILTINS = [
    Builtin("print", _print, 0, None),
    Builtin("str", _str, 1, 1),
    Builtin("len", _len, 1, 1),
    Builtin("range", _range, 1, 3),
    Builtin("push", _push, 2, 2),
    Builtin("pop", _pop, 1, 1),
    Builtin("__import__", _import, 1, 1),
]


def install_builtins(env: Environment) -> None:
    for builtin in BUILTINS:
        env.define(builtin.name, "function", builtin)
