"""Control-flow signals.

``return``, ``break`` and ``continue`` unwind the interpreter's Python stack by
raising one of these. They are caught by whichever construct they belong to
(a function call or a loop); if one escapes to the top it becomes an error.
"""

from __future__ import annotations

from lark import Tree

from .values import PKObject


class ControlFlow(Exception):
    """Base class for non-error unwinding."""

    def __init__(self, node: Tree):
        super().__init__()
        self.node = node  # where the statement was written, for error messages


class BreakSignal(ControlFlow):
    pass


class ContinueSignal(ControlFlow):
    pass


class ReturnSignal(ControlFlow):
    def __init__(self, node: Tree, value: PKObject):
        super().__init__(node)
        self.value = value
