"""Errors raised while running a pickles program.

Two kinds of exception live here:

* ``Fault``   - raised by runtime code (values, builtins) that has no idea where
                in the source it is running. It only carries a name and message.
* ``PKError`` - a fault pinned to a source location, ready to print. The
                interpreter turns every ``Fault`` into a ``PKError`` using the
                innermost syntax node that was being evaluated.
"""

from __future__ import annotations

from lark import Token, Tree

class Fault(Exception):
    """A runtime error that has not been given a source location yet."""

    def __init__(self, error_name: str, message: str):
        super().__init__(f"{error_name}: {message}")
        self.error_name = error_name
        self.message = message


class PKError(Exception):
    """A user-facing error with a source location."""

    def __init__(
        self,
        error_name: str,
        message: str,
        line: int = 1,
        column: int = 1,
        end_column: int | None = None,
        source: str = "",
        source_path: str | None = None
    ):
        super().__init__(f"{error_name}: {message}")
        self.error_name = error_name
        self.message = message
        self.line = line
        self.column = column
        self.end_column = end_column
        self.source = source
        self.source_path = source_path

    @classmethod
    def at(
        cls,
        node: Token | Tree,
        error_name: str,
        message: str,
        source: str = "",
        path: str | None = None
    ) -> PKError:
        line, column, end_column = locate(node)
        return cls(error_name, message, line, column, end_column, source, path)

    def format(self) -> str:
        from .highlighter import highlight
        
        header = (
            f"[\x1b[1;31m{self.error_name}\x1b[0m]\x1b[1m: {self.message}\x1b[0m\n"
            f"\x1b[1;93m | File: {self.source_path or "REPL"}\n"
            f"\x1b[92m | Line: \x1b[96m{self.line}\x1b[92m, Column: \x1b[96m{self.column}\x1b[0m"
        )
        if not self.source:
            return header
        lines = self.source.splitlines()
        if not (1 <= self.line <= len(lines)):
            return header
        src_line = lines[self.line - 1]
        width = max(1, (self.end_column or self.column + 1) - self.column)
        # Keep tabs as tabs so the carets stay under the right characters.
        indent = "".join("\t" if ch == "\t" else " " for ch in src_line[: self.column - 1])
        return f"{header}\n  {highlight(src_line)}  {indent}\x1b[2m{'^' * width}\x1b[0m"

    def __str__(self) -> str:
        return self.format()


def locate(node: Token | Tree) -> tuple[int, int, int | None]:
    """Return ``(line, column, end_column)`` for a token or a tree."""
    if isinstance(node, Token):
        return node.line, node.column, node.end_column

    meta = node.meta
    if getattr(meta, "empty", True):
        return 1, 1, None
    # A caret under a multi-line node would be meaningless, so only keep the
    # end column when the node starts and ends on the same line.
    end_column = meta.end_column if meta.end_line == meta.line else None
    return meta.line, meta.column, end_column
