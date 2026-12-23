"""Helpers shared by compilers that translate scopes, loops and functions."""

from __future__ import annotations

from lark import Tree

LOOPS = ("while_stmt", "for_stmt", "foreach_stmt")


def has_closure(nodes) -> bool:
    return any(
        isinstance(n, Tree) and any(t.data in ("fn_decl", "class_decl") for t in n.iter_subtrees())
        for n in nodes
    )


def contains_continue(block: Tree) -> bool:
    """Is there a ``continue`` that belongs to the loop whose body this is?"""
    def walk(node) -> bool:
        if not isinstance(node, Tree):
            return False
        if node.data == "continue_stmt":
            return True
        if node.data in (*LOOPS, "fn_decl", "class_decl"):
            return False
        return any(walk(child) for child in node.children)
    return any(walk(child) for child in block.children)


class Scope:
    """The names a pickles scope has defined so far (mirrors the interpreter)."""

    def __init__(self, parent: Scope | None = None):
        self.parent = parent
        self.names: set[str] = set()
        self.modules: set[str] = set()  # names bound to a `use`d module

    def is_module(self, name: str) -> bool:
        scope = self
        while scope is not None:
            if name in scope.names:
                return name in scope.modules
            scope = scope.parent
        return False

    def visible(self, name: str) -> bool:
        scope = self
        while scope is not None:
            if name in scope.names:
                return True
            scope = scope.parent
        return False
