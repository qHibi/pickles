"""Runtime values for the built-in types.

Every value is a ``PKObject``. Operators are dispatched through
``PKObject.binary(op, right)`` / ``PKObject.unary(op)``, which return
``NotImplemented`` when the operand types do not support the operator; the
interpreter turns that into a ``TypeError``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

from .errors import Fault

# --------------------------------------------------------------------- integers

INT_SPECS: dict[str, tuple[int, bool]] = {
    "i8":  (8, True),
    "u8":  (8, False),
    "i16": (16, True),
    "u16": (16, False),
    "i32": (32, True),
    "u32": (32, False),
    "i64": (64, True),
    "u64": (64, False),
}


def wrap_int(value: int, bits: int, signed: bool) -> int:
    modulus = 1 << bits              # 256 for 8-bit, 65536 for 16-bit, etc.
    wrapped = value & (modulus - 1)  # identical to value % modulus in Python
    if signed and wrapped >= (modulus >> 1):
        wrapped -= modulus
    return wrapped


def transform(target_type: str, num: int) -> int:
    bits, signed = INT_SPECS[target_type]
    return wrap_int(int(num), bits, signed)


def _truncated_div(a: int, b: int) -> int:
    """Integer division that rounds toward zero (like C and Rust)."""
    quotient = abs(a) // abs(b)
    return -quotient if (a < 0) != (b < 0) else quotient


# ------------------------------------------------------------------------- base


class PKObject:
    """Base class of every runtime value."""

    type: str = "object"

    # -- naming / display ------------------------------------------------------

    def type_label(self) -> str:
        """The type name shown in error messages."""
        return self.type

    def display(self) -> str:
        """What ``print`` shows."""
        return f"<{self.type_label()}>"

    def inspect(self) -> str:
        """How the value looks when nested inside another value (a list)."""
        return self.display()

    def __str__(self) -> str:
        return self.display()

    # -- semantics -------------------------------------------------------------

    def truthy(self) -> bool:
        return True

    def is_instance_of(self, type_name: str) -> bool:
        return self.type == type_name

    def equals(self, other: PKObject) -> bool:
        return self is other

    def binary(self, op: str, right: PKObject):
        if op == "eq":
            return Bool(self.equals(right))
        if op == "neq":
            return Bool(not self.equals(right))
        return NotImplemented

    def unary(self, op: str):
        return NotImplemented

    def reflected_binary(self, op: str, left: PKObject):
        """Second chance for ``left <op> self`` when ``left`` can't do it."""
        return NotImplemented

    # -- attributes, containers, iteration ------------------------------------

    def get_attribute(self, name: str) -> PKObject | None:
        return None

    def set_attribute(self, name: str, value: PKObject) -> None:
        raise Fault(
            "AttributeError",
            f"Cannot set attribute {name!r} on {self.type_label()!r}",
        )

    def iterate(self) -> Iterator[PKObject]:
        raise Fault("IterationError", f"{self.type_label()!r} is not iterable")

    def length(self) -> int:
        raise Fault("TypeError", f"{self.type_label()!r} has no length")

    def get_item(self, index: PKObject) -> PKObject:
        raise Fault("TypeError", f"{self.type_label()!r} does not support indexing")

    def set_item(self, index: PKObject, value: PKObject) -> None:
        raise Fault(
            "TypeError", f"{self.type_label()!r} does not support item assignment"
        )


def _resolve_index(index: PKObject, length: int) -> int:
    """Turn a PK index (negative counts from the end) into a Python index."""
    if not isinstance(index, Number):
        raise Fault(
            "TypeError", f"Indices must be numbers, got {index.type_label()!r}"
        )
    i = index.value
    if i < 0:
        i += length
    if not 0 <= i < length:
        raise Fault(
            "IndexError", f"Index {index.value} is out of range for length {length}"
        )
    return i


# ---------------------------------------------------------------------- scalars


class Number(PKObject):
    type = "Number"

    def __init__(self, true_type: str, value: int):
        self.true_type = true_type
        self.value = transform(true_type, value)

    def type_label(self) -> str:
        return self.true_type

    def truthy(self) -> bool:
        return self.value != 0

    def display(self) -> str:
        return str(self.value)

    def equals(self, other: PKObject) -> bool:
        return isinstance(other, Number) and self.value == other.value

    def _same_type(self, value: int) -> Number:
        return Number(self.true_type, value)

    def unary(self, op: str):
        if op == "neg":
            return self._same_type(-self.value)
        return NotImplemented

    def binary(self, op: str, right: PKObject):
        if not isinstance(right, Number):
            return super().binary(op, right)

        a, b = self.value, right.value
        match op:
            case "add":
                return self._same_type(a + b)
            case "sub":
                return self._same_type(a - b)
            case "mul":
                return self._same_type(a * b)
            case "div" | "mod":
                if b == 0:
                    raise Fault("ZeroDivisionError", "Division by zero")
                quotient = _truncated_div(a, b)
                return self._same_type(quotient if op == "div" else a - b * quotient)
            case "lt":
                return Bool(a < b)
            case "le":
                return Bool(a <= b)
            case "gt":
                return Bool(a > b)
            case "ge":
                return Bool(a >= b)
        return super().binary(op, right)


class Bool(PKObject):
    type = "bool"

    def __init__(self, value: bool):
        self.value = value

    def truthy(self) -> bool:
        return self.value

    def display(self) -> str:
        return "true" if self.value else "false"

    def equals(self, other: PKObject) -> bool:
        return isinstance(other, Bool) and self.value == other.value


class Null(PKObject):
    """The absence of a value: what a ``void`` function gives back."""

    type = "void"

    def truthy(self) -> bool:
        return False

    def display(self) -> str:
        return "undefined"

    def equals(self, other: PKObject) -> bool:
        return isinstance(other, Null)


class Str(PKObject):
    type = "str"

    def __init__(self, value: str):
        self.value = value

    def truthy(self) -> bool:
        return bool(self.value)

    def display(self) -> str:
        return self.value

    def inspect(self) -> str:
        return json.dumps(self.value, ensure_ascii=False)

    def equals(self, other: PKObject) -> bool:
        return isinstance(other, Str) and self.value == other.value

    def binary(self, op: str, right: PKObject):
        if not isinstance(right, Str):
            return super().binary(op, right)
        a, b = self.value, right.value
        match op:
            case "add":
                return Str(a + b)
            case "lt":
                return Bool(a < b)
            case "le":
                return Bool(a <= b)
            case "gt":
                return Bool(a > b)
            case "ge":
                return Bool(a >= b)
        return super().binary(op, right)

    def iterate(self) -> Iterator[PKObject]:
        for char in self.value:
            yield Str(char)

    def length(self) -> int:
        return len(self.value)

    def get_item(self, index: PKObject) -> PKObject:
        return Str(self.value[_resolve_index(index, len(self.value))])


# ------------------------------------------------------------------- containers


class List(PKObject):
    type = "list"

    def __init__(self, items: list[PKObject]):
        self.items = items

    def truthy(self) -> bool:
        return bool(self.items)

    def display(self) -> str:
        return "[" + ", ".join(item.inspect() for item in self.items) + "]"

    def equals(self, other: PKObject) -> bool:
        return (
            isinstance(other, List)
            and len(self.items) == len(other.items)
            and all(a.equals(b) for a, b in zip(self.items, other.items))
        )

    def iterate(self) -> Iterator[PKObject]:
        # Index-based so a loop body that appends to the list sees the new items.
        i = 0
        while i < len(self.items):
            yield self.items[i]
            i += 1

    def length(self) -> int:
        return len(self.items)

    def get_item(self, index: PKObject) -> PKObject:
        return self.items[_resolve_index(index, len(self.items))]

    def set_item(self, index: PKObject, value: PKObject) -> None:
        self.items[_resolve_index(index, len(self.items))] = value


class Range(PKObject):
    """A lazy arithmetic sequence, made by the ``range`` builtin."""

    type = "range"

    def __init__(self, start: int, stop: int, step: int = 1):
        if step == 0:
            raise Fault("ValueError", "range() step must not be zero")
        self.start, self.stop, self.step = start, stop, step

    def _values(self) -> range:
        return range(self.start, self.stop, self.step)

    def truthy(self) -> bool:
        return len(self._values()) > 0

    def display(self) -> str:
        if self.step == 1:
            return f"range({self.start}, {self.stop})"
        return f"range({self.start}, {self.stop}, {self.step})"

    def iterate(self) -> Iterator[PKObject]:
        for value in self._values():
            yield Number("i32", value)

    def length(self) -> int:
        return len(self._values())

types = {
    "Number", "Null", "Bool", "Str", "List", "Range",
    *INT_SPECS.keys(),
}
