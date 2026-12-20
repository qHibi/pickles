"""Pygments lexer and terminal highlighter for the Pickles language."""

from copy import copy
from pathlib import Path

from .values import types

from lark import Lark
from lark.utils import TextSlice
from lark.exceptions import UnexpectedCharacters
from lark.lexer import BasicLexer, LexerState
from pygments import highlight as _pygments_highlight
from pygments.formatters import Terminal256Formatter
from pygments.lexer import Lexer
from pygments.token import (
    Comment,
    Error,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    Text,
    Whitespace,
)

DEFAULT_GRAMMAR_PATH = Path(__file__).resolve().parent / "grammar.lark"

NAMED_TOKENS = {
    "INT_TYPE": Keyword.Type,
    "CNAME": Name,
    "INT": Number.Integer,
    "ESCAPED_STRING": String.Double,
    "WS": Whitespace,
    "CPP_COMMENT": Comment.Single,
    "C_COMMENT": Comment.Multiline,
}

BOOLEAN_LITERALS = {"true", "false"}
OPERATORS = {"=", "==", "!=", ">", ">=", "<", "<=", "+", "-", "*", "/", "%", "&"}
PUNCTUATION = {"(", ")", "{", "}", "[", "]", ";", ":", ",", "."}


def _classify_anon(value: str):
    if value in BOOLEAN_LITERALS:
        return Keyword.Constant
    if value in OPERATORS:
        return Operator
    if value in PUNCTUATION:
        return Punctuation
    if value.isalpha():
        return Keyword
    return Text


class PicklesLexer(Lexer):
    name = "Pickles"
    aliases = ["pickles"]
    filenames = ["*.pkl", "*.pickles"]

    def __init__(self, grammar_path: Path | str = DEFAULT_GRAMMAR_PATH, **options):
        super().__init__(**options)
        grammar_text = Path(grammar_path).read_text(encoding="utf-8")
        parser = Lark(grammar_text, parser="earley")
        self._token_map = dict(NAMED_TOKENS)
        for term in parser.terminals:
            if term.name.startswith("__ANON_"):
                self._token_map[term.name] = _classify_anon(term.pattern.value)

        lexer_conf = copy(parser.lexer_conf)
        lexer_conf.ignore = ()
        self._scanner = BasicLexer(lexer_conf)
    def _scan_all(self, text: str) -> list[tuple[int, str, str]]:
        raw: list[tuple[int, str, str]] = []
        pos = 0
        end = len(text)
        while pos < end:
            try:
                lex_state = LexerState(TextSlice(text, pos, end))
                for tok in self._scanner.lex(lex_state, None):
                    start = tok.start_pos
                    if start > pos:
                        raw.append((pos, "__ERROR__", text[pos:start]))
                    raw.append((start, tok.type, str(tok)))
                    pos = start + len(tok)
                break
            except UnexpectedCharacters as exc:
                err_pos = exc.pos_in_stream
                if err_pos > pos:
                    raw.append((pos, "__TEXT__", text[pos:err_pos]))
                raw.append((err_pos, "__ERROR__", text[err_pos]))
                pos = err_pos + 1
        return raw

    def get_tokens_unprocessed(self, text: str):
        raw = self._scan_all(text)
        total = len(raw)

        for i, (start, tok_type, value) in enumerate(raw):
            if tok_type == "__ERROR__":
                yield start, Error, value
                continue
            if tok_type == "__TEXT__":
                yield start, Text, value
                continue

            if tok_type == "CNAME":
                if value in types:
                    yield start, Keyword.Type, value
                    continue
                next_non_ws = next(
                    (raw[j][2] for j in range(i + 1, total) if raw[j][1] != "WS"),
                    None,
                )
                if next_non_ws == "(":
                    yield start, Name.Function, value
                    continue

            yield start, self._token_map.get(tok_type, Text), value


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

