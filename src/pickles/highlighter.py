"""Pygments lexer and terminal highlighter for the Pickles language.

The keyword list comes from the grammar (``syntax.keywords()``), so a keyword
added to ``grammar.lark`` is highlighted without touching this file.
"""

from __future__ import annotations

import re

from pygments import highlight as _pygments_highlight
from pygments.formatters import Terminal256Formatter
from pygments.lexer import RegexLexer, bygroups
from pygments.token import (
    Comment,
    Error,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    Whitespace,
)

from .prelude import BUILTINS
from .syntax import keywords
from .values import INT_SPECS

CONSTANTS = {"true", "false"}
# type names that are not integer types: `x: str`, `f(): void`, `p: class`
OTHER_TYPES = {"str", "bool", "list", "void", "class", "function", "range"}
PSEUDO_VARIABLES = {"self", "super"}
BUILTIN_NAMES = {builtin.name for builtin in BUILTINS} | {"__lua", "__go"}
TYPE_NAMES = OTHER_TYPES | set(INT_SPECS)

IDENT = r"[A-Za-z_][A-Za-z0-9_]*"


def _word(lexer, match):
    """Colour an identifier by what it is; names followed by ``(`` are calls."""
    word = match.group()
    start = match.start()
    if word in CONSTANTS:
        yield start, Keyword.Constant, word
    elif word in keywords():
        yield start, Keyword, word
    elif word in TYPE_NAMES:
        yield start, Keyword.Type, word
    elif word in PSEUDO_VARIABLES:
        yield start, Name.Builtin.Pseudo, word
    elif re.match(r"\s*\(", match.string[match.end():]):
        yield start, Name.Builtin if word in BUILTIN_NAMES else Name.Function, word
    else:
        yield start, Name, word


class PicklesLexer(RegexLexer):
    name = "Pickles"
    aliases = ["pickles", "pk"]
    filenames = ["*.pk", "*.pkl", "*.pickles"]

    tokens = {
        "root": [
            (r"\s+", Whitespace),
            (r"//[^\n]*", Comment.Single),
            (r"/\*", Comment.Multiline, "comment"),
            # #(if COMPILE_TARGET == "lua") -- see preprocess.py
            (r'#\((?:[^()"]|"[^"\n]*"|\([^()]*\))*\)', Comment.Preproc),
            (r'"(?:[^"\\\n]|\\.)*"', String.Double),
            (r'"', Error),  # a string that never closes
            (r"\d+(?![\w.])", Number.Integer),
            (rf"(class)(\s+)({IDENT})", bygroups(Keyword, Whitespace, Name.Class)),
            (
                rf"(extends)(\s+)({IDENT}(?:\.{IDENT})*)",
                bygroups(Keyword, Whitespace, Name.Class),
            ),
            (IDENT, _word),
            (r"==|!=|<=|>=|[=<>+\-*/%&]", Operator),
            (r"[(){}\[\];:,.]", Punctuation),
            (r".", Error),
        ],
        "comment": [
            (r"[^*]+", Comment.Multiline),
            (r"\*/", Comment.Multiline, "#pop"),
            (r"\*", Comment.Multiline),
        ],
    }


_DEFAULT_LEXER = PicklesLexer()
_DEFAULT_FORMATTER = Terminal256Formatter(style="catppuccin-mocha")


def hightlight(src: str, style: str = "catppuccin-mocha") -> str:
    """Highlight Pickles source code to ANSI escape sequences."""
    formatter = (
        _DEFAULT_FORMATTER
        if style == "catppuccin-mocha"
        else Terminal256Formatter(style=style)
    )
    return _pygments_highlight(src, _DEFAULT_LEXER, formatter)


highlight = hightlight
