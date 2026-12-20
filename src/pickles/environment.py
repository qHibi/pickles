"""Variables and lexical scopes."""

from __future__ import annotations

from .values import PKObject


class Variable:
    def __init__(self, name: str, type: str, value: PKObject):
        self.name = name
        self.type = type
        self.value = value


class Environment:
    """One scope. Lookups fall through to the enclosing scope."""

    def __init__(self, parent: Environment | None = None):
        self.parent = parent
        self.variables: dict[str, Variable] = {}

    def define(self, name: str, type: str, value: PKObject) -> Variable:
        variable = Variable(name, type, value)
        self.variables[name] = variable
        return variable

    def lookup(self, name: str) -> Variable | None:
        scope: Environment | None = self
        while scope is not None:
            if name in scope.variables:
                return scope.variables[name]
            scope = scope.parent
        return None
