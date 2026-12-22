"""Callable values and the class system: functions, classes, instances."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from lark import Token, Tree

from .errors import Fault, did_you_mean
from .typecheck import accepts
from .values import PKObject

if TYPE_CHECKING:
    from .environment import Environment


@dataclass
class Parameter:
    name: str
    type: str


# -------------------------------------------------------------------- callables


class Function(PKObject):
    """A function or method written in pickles."""

    type = "function"

    def __init__(
        self,
        name: str,
        params: list[Parameter],
        return_type: str,
        body: Tree,
        closure: Environment,
        owner: PKClass | None = None,
    ):
        self.name = name
        self.params = params
        self.return_type = return_type
        self.body = body
        self.closure = closure  # the scope the function was declared in
        self.owner = owner      # the class that declared it, for methods
        # (source, path, directory) of the file it was written in, so errors
        # inside it point at that file even when it is called from another one.
        self.origin: tuple | None = None

    def display(self) -> str:
        if self.owner is not None:
            return f"<method {self.owner.name}.{self.name}>"
        return f"<function {self.name}>"


class Builtin(PKObject):
    """A function implemented in Python."""

    type = "function"

    def __init__(
        self,
        name: str,
        fn: Callable[..., PKObject],
        min_args: int = 0,
        max_args: int | None = 0,
    ):
        self.name = name
        self.fn = fn
        self.min_args = min_args
        self.max_args = max_args  # None means "any number"

    def call(self, args: list[PKObject]) -> PKObject:
        too_few = len(args) < self.min_args
        too_many = self.max_args is not None and len(args) > self.max_args
        if too_few or too_many:
            if self.max_args is None:
                expected = f"at least {self.min_args}"
            elif self.min_args == self.max_args:
                expected = str(self.min_args)
            else:
                expected = f"{self.min_args} to {self.max_args}"
            raise Fault(
                "ArgumentError",
                f"{self.name!r} expects {expected} argument(s), got {len(args)}",
            )
        return self.fn(*args)

    def display(self) -> str:
        return f"<builtin {self.name}>"


class BoundMethod(PKObject):
    """A method together with the instance it was looked up on."""

    type = "function"

    def __init__(self, receiver: PKObject, function: Function):
        self.receiver = receiver
        self.function = function

    def display(self) -> str:
        return self.function.display()


# ---------------------------------------------------------------------- classes


@dataclass
class Field:
    name: str
    type: str
    default: Token | Tree | None  # an expression, evaluated per instance
    env: Environment              # where the default is evaluated
    origin: tuple | None = None   # the file the default was written in


class PKClass(PKObject):
    type = "class"

    def __init__(self, name: str, parent: PKClass | None, env: Environment):
        self.name = name
        self.parent = parent
        self.env = env
        self.fields: dict[str, Field] = {}
        self.methods: dict[str, Function] = {}
        self.origin: tuple | None = None

    def lineage(self) -> Iterator[PKClass]:
        """This class, then its parent, then its grandparent, ..."""
        cls: PKClass | None = self
        while cls is not None:
            yield cls
            cls = cls.parent

    def find_method(self, name: str) -> Function | None:
        for cls in self.lineage():
            if name in cls.methods:
                return cls.methods[name]
        return None

    def all_fields(self) -> dict[str, Field]:
        """Every field an instance has, inherited ones first."""
        merged: dict[str, Field] = {}
        for cls in reversed(list(self.lineage())):
            merged.update(cls.fields)
        return merged

    def is_subclass_of(self, name: str) -> bool:
        return any(cls.name == name for cls in self.lineage())

    def display(self) -> str:
        return f"<class {self.name}>"


class Instance(PKObject):
    def __init__(self, cls: PKClass):
        self.cls = cls
        self.attributes: dict[str, PKObject] = {}

    @property
    def type(self) -> str:  # type: ignore[override]
        return self.cls.name

    def is_instance_of(self, type_name: str) -> bool:
        return self.cls.is_subclass_of(type_name)

    def display(self) -> str:
        return f"<{self.cls.name} instance>"

    def get_attribute(self, name: str) -> PKObject | None:
        if name in self.attributes:
            return self.attributes[name]
        method = self.cls.find_method(name)
        return BoundMethod(self, method) if method is not None else None

    def set_attribute(self, name: str, value: PKObject) -> None:
        field = self.cls.all_fields().get(name)
        if field is None:
            raise Fault(
                "AttributeError",
                f"{self.cls.name!r} has no field {name!r}; declare it in the class body",
            )
        if not accepts(field.type, value):
            raise Fault(
                "MismatchedTypes",
                f"Cannot assign {value.type_label()} to field {name!r} of type {field.type}",
            )
        self.attributes[name] = value


class SuperProxy(PKObject):
    """What ``super`` evaluates to inside a method.

    ``super.method(...)`` looks the method up on the parent class but runs it on
    the current instance.
    """

    type = "super"

    def __init__(self, receiver: Instance, parent: PKClass):
        self.receiver = receiver
        self.parent = parent

    def get_attribute(self, name: str) -> PKObject | None:
        method = self.parent.find_method(name)
        return BoundMethod(self.receiver, method) if method is not None else None

# ---------------------------------------------------------------------- modules


class Module(PKObject):
    """What ``use "file";`` gives you: the names a file defined.

    The module reads straight from the scope its file ran in, so a function in
    the module that changes one of the module's variables is seen by everyone
    holding the module. Names starting with ``_`` are private. Subclasses (the
    Python bridge) only have to say which names exist and how to look one up.
    """

    type = "module"

    def __init__(self, name: str, path: Path | None = None, env: Environment | None = None):
        self.name = name
        self.path = path
        self.env = env

    def display(self) -> str:
        return f"<module {self.name}>"

    def public_names(self) -> list[str]:
        assert self.env is not None
        return [name for name in self.env.variables if not name.startswith("_")]

    def lookup(self, name: str) -> PKObject | None:
        assert self.env is not None
        variable = self.env.variables.get(name)
        return None if variable is None else variable.value

    def get_attribute(self, name: str) -> PKObject:
        if name.startswith("_"):
            raise Fault(
                "ModuleError",
                f"{name!r} is private to module {self.name!r}",
                "Names that start with '_' are not shared with the code that uses a module.",
            )
        value = self.lookup(name)
        if value is None:
            names = self.public_names()
            raise Fault(
                "ModuleError",
                f"Module {self.name!r} has no member {name!r}",
                did_you_mean(name, names, "`")
                or (f"It defines: {', '.join(sorted(names)[:8])}" if names else "It defines nothing."),
            )
        return value
