"""The bridge between Python values and pickles values.

``to_pk`` turns any Python value into a ``PKObject`` and ``from_pk`` turns a
``PKObject`` back, so code that talks to Python (``__import__``, a stdlib
module written on top of it) never has to wrap or unwrap anything by hand.

Plain data is converted by value:

    None -> void        bool -> bool         int -> i32 / i64 / u64 (whichever fits)
    str  -> str         list, tuple -> list  range -> range

A list is copied on the way in, so changing it in pickles does not change the
Python list it came from. Everything else (floats, dicts, files, ...) is wrapped
in a ``PyObject``, a handle that forwards attribute access, calls, indexing,
iteration and arithmetic to the real Python object and converts what comes back.
Handles are opaque to Python's side too: ``from_pk`` gives the real object back.

pickles functions and classes can be handed to Python as callbacks, e.g.
``reduce(add, [1, 2, 3])``; that needs the running ``Program``, so ``from_pk``
and ``PyObject.call`` take it as an optional argument.
"""

from __future__ import annotations

import importlib
import operator
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager

from .errors import Fault, PKError, did_you_mean
from .objects import BoundMethod, Builtin, Function, Module, PKClass
from .signals import ControlFlow
from .values import Bool, List, Null, Number, PKObject, Range, Str

# Integer types a Python int is tried against, narrowest first.
_INT_TYPES = [
    ("i32", -(2**31), 2**31 - 1),
    ("i64", -(2**63), 2**63 - 1),
    ("u64", 0, 2**64 - 1),
]


@contextmanager
def _python_errors(what: str):
    """Report an exception raised by Python code as a pickles error."""
    try:
        yield
    except (Fault, PKError, ControlFlow):
        raise  # these come from pickles code that Python called back into
    except Exception as error:  # SystemExit and KeyboardInterrupt still get through
        raise Fault(
            "PythonError",
            f"{type(error).__name__}: {error}",
            f"This was raised by Python while running {what}.",
        ) from error


# ------------------------------------------------------------------ conversions


def to_pk(value) -> PKObject:
    """Convert a Python value to a pickles value."""
    if isinstance(value, PKObject):
        return value
    if value is None:
        return Null()
    if isinstance(value, bool):  # before int: True is an int in Python
        return Bool(value)
    if isinstance(value, int):
        for type_name, low, high in _INT_TYPES:
            if low <= value <= high:
                return Number(type_name, value)
        raise Fault(
            "ConversionError",
            f"The Python integer {value} does not fit in 64 bits",
            "pickles integers are at most 64 bits wide (i64 or u64).",
        )
    if isinstance(value, str):
        return Str(str(value))
    if isinstance(value, (list, tuple)):
        return List([to_pk(item) for item in value])
    if isinstance(value, range):
        return Range(value.start, value.stop, value.step)
    if isinstance(value, types.ModuleType):
        return PyModule(value, value.__name__)
    return PyObject(value)


def from_pk(value: PKObject, program=None):
    """Convert a pickles value to a Python value.

    Values with no Python equivalent (instances, modules) are passed through
    unchanged as opaque handles. With a ``program``, pickles functions, methods
    and classes become Python callables that run inside that program.
    """
    if isinstance(value, Null):
        return None
    if isinstance(value, (Bool, Number, Str)):
        return value.value
    if isinstance(value, List):
        return [from_pk(item, program) for item in value.items]
    if isinstance(value, Range):
        return range(value.start, value.stop, value.step)
    if isinstance(value, PyObject):
        return value.value
    if isinstance(value, PyModule):
        return value.module
    if program is not None and isinstance(value, (Function, BoundMethod, Builtin, PKClass)):
        def call_back(*args):
            result = program.call_value(value, [to_pk(arg) for arg in args])
            return from_pk(result, program)

        return call_back
    return value


# ----------------------------------------------------------------------- handles

_OPERATORS = {
    "add": operator.add,
    "sub": operator.sub,
    "mul": operator.mul,
    "div": operator.truediv,
    "mod": operator.mod,
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
}


def _apply(op: str, left, right):
    function = _OPERATORS.get(op)
    if function is None:
        return NotImplemented
    try:
        return to_pk(function(left, right))
    except TypeError:
        return NotImplemented  # the interpreter words the TypeError
    except ZeroDivisionError as error:
        raise Fault("ZeroDivisionError", str(error)) from None
    except Exception as error:
        raise Fault("PythonError", f"{type(error).__name__}: {error}") from error


class PyObject(PKObject):
    """A handle to a Python object that has no pickles equivalent."""

    type = "pyobject"

    def __init__(self, value):
        self.value = value

    def type_label(self) -> str:
        return f"python {type(self.value).__name__}"

    def is_instance_of(self, type_name: str) -> bool:
        return type_name == "pyobject" or any(
            cls.__name__ == type_name for cls in type(self.value).__mro__
        )

    def display(self) -> str:
        return str(self.value)

    def inspect(self) -> str:
        return repr(self.value)

    def truthy(self) -> bool:
        with _python_errors("a truth test"):
            return bool(self.value)

    def equals(self, other: PKObject) -> bool:
        try:
            return bool(self.value == from_pk(other))
        except Exception:
            return False

    def binary(self, op: str, right: PKObject):
        if op in ("eq", "neq"):
            return super().binary(op, right)
        return _apply(op, self.value, from_pk(right))

    def reflected_binary(self, op: str, left: PKObject):
        if op in ("eq", "neq"):
            return NotImplemented
        return _apply(op, from_pk(left), self.value)

    def unary(self, op: str):
        if op == "neg":
            try:
                return to_pk(operator.neg(self.value))
            except TypeError:
                return NotImplemented
        return NotImplemented

    # -- attributes ------------------------------------------------------------

    def get_attribute(self, name: str) -> PKObject | None:
        _refuse_private(name, self.type_label())
        with _python_errors(f"attribute {name!r}"):
            try:
                return to_pk(getattr(self.value, name))
            except AttributeError:
                return None

    def set_attribute(self, name: str, value: PKObject) -> None:
        _refuse_private(name, self.type_label())
        with _python_errors(f"setting attribute {name!r}"):
            setattr(self.value, name, from_pk(value))

    # -- calling, indexing, iterating -------------------------------------------

    def call(self, args: list[PKObject], program=None) -> PKObject:
        if not callable(self.value):
            raise Fault("TypeError", f"{self.type_label()!r} is not callable")
        name = getattr(self.value, "__qualname__", None) or repr(self.value)
        with _python_errors(f"{name}()"):
            return to_pk(self.value(*[from_pk(arg, program) for arg in args]))

    def iterate(self) -> Iterator[PKObject]:
        try:
            iterator = iter(self.value)
        except TypeError:
            raise Fault("IterationError", f"{self.type_label()!r} is not iterable") from None
        with _python_errors("iteration"):
            for item in iterator:
                yield to_pk(item)

    def length(self) -> int:
        try:
            return len(self.value)
        except TypeError:
            raise Fault("TypeError", f"{self.type_label()!r} has no length") from None

    def get_item(self, index: PKObject) -> PKObject:
        with _python_errors("indexing"):
            try:
                return to_pk(self.value[from_pk(index)])
            except TypeError:
                raise Fault(
                    "TypeError", f"{self.type_label()!r} does not support indexing"
                ) from None

    def set_item(self, index: PKObject, value: PKObject) -> None:
        with _python_errors("item assignment"):
            try:
                self.value[from_pk(index)] = from_pk(value)
            except TypeError:
                raise Fault(
                    "TypeError", f"{self.type_label()!r} does not support item assignment"
                ) from None


def _refuse_private(name: str, what: str) -> None:
    """Names starting with ``_`` (dunders, internals) are not reachable."""
    if name.startswith("_"):
        raise Fault(
            "AttributeError",
            f"{name!r} is private to {what!r}",
            "Names that start with '_' on Python objects are not available from pickles.",
        )


class PyModule(Module):
    """A Python module, as returned by ``__import__("name")``.

    Members are converted when they are looked up, so nothing has to be copied
    or listed up front.
    """

    def __init__(self, module: types.ModuleType, name: str | None = None):
        super().__init__(name or module.__name__)
        self.module = module

    def display(self) -> str:
        return f"<python module {self.name}>"

    def public_names(self) -> list[str]:
        return [name for name in dir(self.module) if not name.startswith("_")]

    def lookup(self, name: str) -> PKObject | None:
        try:
            return to_pk(getattr(self.module, name))
        except AttributeError:
            return None


def import_python(name: str) -> PyModule:
    """Import a Python module by name: ``__import__("math")``."""
    try:
        module = importlib.import_module(name)
    except ImportError:
        raise Fault(
            "ImportError",
            f"There is no Python module named {name!r}",
            did_you_mean(name, sorted(sys.stdlib_module_names), "\"")
            or "Check the spelling, and that the package is installed in this Python.",
        ) from None
    except Exception as error:  # e.g. an empty name, or a module that fails to load
        raise Fault("ImportError", f"Importing {name!r} failed: {type(error).__name__}: {error}") from error
    return PyModule(module, name)
