from dataclasses import dataclass
from lark import Token, Tree
import sys

@dataclass
class PKError(Exception):
    error_name: str
    message: str
    line: int
    column: int
    end_column: int | None = None
    source: str = ""

    def format(self) -> str:
        header = f"{self.error_name}: {self.message}\nLine: {self.line}, Column: {self.column}"
        if not self.source:
            return header
        lines = self.source.splitlines()
        if not (1 <= self.line <= len(lines)):
            return header
        src_line = lines[self.line - 1]
        width = max(1, (self.end_column or self.column + 1) - self.column)
        pointer = " " * (self.column - 1) + "^" * width
        return f"{header}\n  {src_line}\n  {pointer}"

def send_error(
    program,
    node,
    error_name,
    message
):
    line = node.line if isinstance(node, Token) else node.meta.line
    col = node.column if isinstance(node, Token) else node.meta.column
    end_col = node.end_column if isinstance(node, Token) else node.meta.end_column
    source = program.source
    print(PKError(
        error_name,
        message,
        line,
        col,
        end_col,
        source
    ).format())
    sys.exit(-1)

