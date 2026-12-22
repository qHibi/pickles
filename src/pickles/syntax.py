"""Parsing, and turning the parser's failures into errors a programmer can act on.

Lark reports a bad program as one of a few exceptions that only say "unexpected
X, expected one of <a long list of terminal names>". ``explain`` looks at what
the programmer most likely meant (a missing ``;``, an unclosed ``{``, ``elif``
instead of ``else if``, ``i++`` ...) and turns the failure into a ``PKError``
with a short message and a ``hint`` saying how to fix it.

The checks in ``_Diagnoser.parse_error`` run from the most specific to the most
general and stop at the first one that applies, so the order matters.
"""

from __future__ import annotations

import difflib
import re
from functools import cache

from lark import Lark, Token, Tree
from lark.exceptions import (
    UnexpectedCharacters,
    UnexpectedEOF,
    UnexpectedInput,
    UnexpectedToken,
)
from lark.lexer import PatternStr

from .errors import PKError
from .preprocess import INTERPRETER, preprocess

# ------------------------------------------------------------------------ parser


@cache
def build_parser() -> Lark:
    return Lark.open(
        "grammar.lark",
        rel_to=__file__,
        start="start",
        parser="lalr",
        propagate_positions=True,
    )


def parse(source: str, path: str | None = None, target: str = INTERPRETER) -> Tree:
    """Parse ``source`` as it reads for ``target`` (see ``preprocess``).

    Raises a ``PKError`` that explains what is wrong.
    """
    code = preprocess(source, target, path)  # same length and lines as ``source``
    try:
        return build_parser().parse(code)
    except UnexpectedInput as error:
        raise explain(error, source, path) from None


# -------------------------------------------------------- what the grammar knows


@cache
def _literals() -> dict[str, str]:
    """Terminal name -> the exact text it matches, for fixed-text terminals."""
    return {
        t.name: t.pattern.value
        for t in build_parser().terminals
        if isinstance(t.pattern, PatternStr)
    }


@cache
def keywords() -> list[str]:
    return sorted(text for text in _literals().values() if text.isalpha())


_FRIENDLY = {
    "CNAME": "a name",
    "INT": "a number",
    "ESCAPED_STRING": "a string",
    "INT_TYPE": "a type",
    "$END": "the end of the file",
}


def _as_text(terminal_names) -> set[str]:
    """Terminal names -> the text they match (``SEMICOLON`` -> ``;``).

    Terminals that don't match fixed text (names, numbers ...) keep their name.
    """
    literals = _literals()
    return {literals.get(str(name), str(name)) for name in terminal_names}


def _describe(text: str) -> str:
    return _FRIENDLY.get(text) or f"'{text}'"


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " or " + items[-1]


# ------------------------------------------------------------------ common slips

# Words people bring from other languages, and what to write in pickles instead.
_ELSE_IF = "Chain conditions with `else if`:\n  if a { ... } else if b { ... } else { ... }"
_FUNCTION = (
    "Functions are declared by name, with typed parameters and a return type:\n"
    "  add(a: i32, b: i32): i32 { return a + b; }"
)
_VARIABLE = (
    "Variables need no keyword. Write `name = value;`, or give the type with\n"
    "`name: type = value;`."
)
_TYPE = (
    "A type goes after the name, behind a colon:  count: i32 = 5;\n"
    "The integer types are i8, i16, i32, i64 and u8, u16, u32, u64."
)
_USE = 'Load a module with `use "name";` (or `use "./file";` for a file next to this one).'
_LOGIC = (
    "Pickles has no logical operators yet. To combine conditions, nest `if` "
    "statements:\n  if a { if b { ... } }"
)
_BRACES = "Blocks are wrapped in braces: `if cond { ... }`, `while cond { ... }`."

_NOT_PICKLES: dict[str, str] = {
    "elif": _ELSE_IF,
    "elseif": _ELSE_IF,
    "elsif": _ELSE_IF,
    "function": _FUNCTION,
    "func": _FUNCTION,
    "fun": _FUNCTION,
    "fn": _FUNCTION,
    "def": _FUNCTION,
    "let": _VARIABLE,
    "var": _VARIABLE,
    "const": _VARIABLE,
    "val": _VARIABLE,
    "int": _TYPE,
    "integer": _TYPE,
    "long": _TYPE,
    "short": _TYPE,
    "float": "Pickles has no decimal numbers yet, only whole numbers (i8 ... u64).",
    "double": "Pickles has no decimal numbers yet, only whole numbers (i8 ... u64).",
    "string": "The text type is called `str`:  name: str = \"hi\";",
    "boolean": "The boolean type is called `bool`:  done: bool = true;",
    "foreach": "Loop over the items of something with `for item in items { ... }`.",
    "import": _USE,
    "require": _USE,
    "include": _USE,
    "from": _USE,
    "new": 'Make an object by calling its class: `Dog("Rex")`. There is no `new`.',
    "and": _LOGIC,
    "or": _LOGIC,
    "not": _LOGIC,
    "then": _BRACES,
    "end": _BRACES,
    "endif": _BRACES,
    "begin": _BRACES,
    "do": "There is no do-while. Use `while cond { ... }`.",
    "until": "There is no `until`. Use `while` with the opposite condition.",
    "switch": "There is no `switch`. Use `if` / `else if` / `else`.",
    "match": "There is no `match`. Use `if` / `else if` / `else`.",
    "inherits": "Inherit with `extends`:  class Dog extends Animal { ... }",
    "implements": "Inherit with `extends`:  class Dog extends Animal { ... }",
    "True": "Booleans are lowercase: `true` and `false`.",
    "False": "Booleans are lowercase: `true` and `false`.",
}

# A keyword where it is not allowed is lexed as a plain name, so these show up as
# the word in front of (or at) the spot where parsing stopped.
_KEYWORD_MISUSE: dict[str, tuple[str, str]] = {
    "else": (
        "'else' without an 'if'",
        "`else` has to follow the '}' of an `if` block directly:\n"
        "  if cond { ... } else { ... }",
    ),
    "in": (
        "'in' only works in a `for` loop",
        "Loop over items with `for item in items { ... }`. "
        "There is no membership operator yet.",
    ),
    "extends": (
        "'extends' only goes after a class name",
        "Inherit like this:  class Dog extends Animal { ... }",
    ),
    "as": (
        "'as' only goes after a `use`",
        'Rename an imported module with  use "module" as name;',
    ),
    "return": ("'return' has to start a statement", "Write it on its own:  return value;"),
    "break": ("'break' has to start a statement", "Write it on its own:  break;"),
    "continue": ("'continue' has to start a statement", "Write it on its own:  continue;"),
}

_TYPE_NAMES = re.compile(r"[iu](8|16|32|64)|str|bool|list|void")

_PAIRS = {"(": ")", "[": "]", "{": "}"}
_OPENING = {close: open_ for open_, close in _PAIRS.items()}
_ARITHMETIC = {"+", "-", "*", "/", "%"}
_VALUE_START = {"CNAME", "INT", "ESCAPED_STRING", "TRUE", "FALSE"}

# What a character the lexer rejects usually means.
_SYMBOL_HINTS = {
    "#": "Comments start with `//` (to the end of the line) or `/* ... */`.",
    "!": (
        "'!' only exists as part of '!='. There is no logical not yet; "
        "compare with `==` or `!=` instead."
    ),
    "|": "There is no '|' or '||' operator yet. Nest `if` statements to combine conditions.",
    "?": "There is no '?' operator. Use an `if` / `else` statement.",
}
_CURLY_QUOTES = "\u201c\u201d\u2018\u2019"

# ----------------------------------------------------------------- the diagnoser

Span = tuple[int, int, int | None]  # line, column, end column


def _span(token: Token) -> Span:
    end = token.end_column if token.end_line == token.line else None
    return token.line, token.column, end


def _join_span(first: Token, last: Token) -> Span:
    end = last.end_column if last.end_line == first.line else None
    return first.line, first.column, end


def _just_after(token: Token) -> Span:
    """The spot right behind a token, where something is missing."""
    return token.end_line, token.end_column, token.end_column + 1


def _last_consumed(error: UnexpectedToken) -> Token | None:
    """The last token the parser accepted, as the parser itself typed it."""
    interactive = getattr(error, "interactive_parser", None)
    if interactive is None:
        return None
    stack = interactive.parser_state.value_stack
    return stack[-1] if stack and isinstance(stack[-1], Token) else None


def _shown(token: Token) -> str:
    return token.value if token.type == "ESCAPED_STRING" else f"'{token.value}'"


class _Diagnoser:
    def __init__(self, source: str, path: str | None):
        self.source = source
        self.path = path
        self.lines = source.splitlines()

    def error(
        self, name: str, message: str, span: Span, hint: str | None = None
    ) -> PKError:
        line, column, end_column = span
        return PKError(name, message, line, column, end_column, self.source, self.path, hint)

    def tokens_before(self, position: int) -> list[Token]:
        """Every token that ends before ``position`` in the source."""
        tokens: list[Token] = []
        try:
            for token in build_parser().lex(self.source):
                if token.start_pos >= position:
                    break
                tokens.append(token)
        except UnexpectedInput:
            pass  # lexing stops at the first bad character; we don't need beyond it
        return tokens

    @staticmethod
    def unclosed(tokens: list[Token]) -> list[Token]:
        """The brackets in ``tokens`` that have not been closed, outermost first."""
        stack: list[Token] = []
        for token in tokens:
            if token.type == "ESCAPED_STRING":
                continue
            if token.value in _PAIRS:
                stack.append(token)
            elif token.value in _OPENING and stack and _PAIRS[stack[-1].value] == token.value:
                stack.pop()
        return stack

    # ---------------------------------------------------------- lexer failures

    def lex_error(self, e: UnexpectedCharacters) -> PKError:
        char, line, column = e.char, e.line, e.column
        text = self.lines[line - 1] if 1 <= line <= len(self.lines) else ""
        rest = text[column - 1:]
        here: Span = (line, column, column + 1)

        if char == '"':
            return self.error(
                "LexError",
                "Unterminated string",
                (line, column, len(text) + 1),
                'A string must end with a closing " on the same line. '
                "Add the missing quote, or use \\n for a line break inside the string.",
            )
        if char == "'":
            close = rest.find("'", 1)
            end = column + close + 1 if close != -1 else column + 1
            return self.error(
                "LexError",
                "Strings use double quotes",
                (line, column, end),
                "Write \"...\" instead of '...'.",
            )
        if char in _CURLY_QUOTES:
            return self.error(
                "LexError",
                f"Curly quote '{char}'",
                here,
                'This is a typographic quote, often pasted from a document. '
                'Replace it with a plain " .',
            )
        if char == "/" and rest.startswith("/*"):
            return self.error(
                "LexError",
                "Unterminated comment",
                (line, column, column + 2),
                "This /* comment is never closed. End it with */ .",
            )
        if char in _SYMBOL_HINTS:
            return self.error("LexError", f"Unknown symbol '{char}'", here, _SYMBOL_HINTS[char])
        if ord(char) > 127:
            return self.error(
                "LexError",
                f"Unexpected character '{char}' (U+{ord(char):04X})",
                here,
                "Outside strings and comments only plain ASCII symbols are allowed.",
            )

        allowed = sorted(_as_text(e.allowed or ()))
        if 0 < len(allowed) <= 4:
            hint = f"Expected {_join([_describe(a) for a in allowed])} here."
        else:
            hint = "This character is not part of the language."
        shown = repr(char) if not char.isprintable() else f"'{char}'"
        return self.error("LexError", f"Unexpected character {shown}", here, hint)

    # --------------------------------------------------------- parser failures

    def parse_error(self, e: UnexpectedToken) -> PKError:
        token: Token = e.token
        # ``accepts`` is what the parser really takes here; ``expected`` is
        # padded with tokens from other contexts that share this parser state.
        expected = _as_text(e.accepts or e.expected)
        if token.type == "$END":
            return self.end_of_file(expected)

        before = self.tokens_before(token.start_pos)
        prev = before[-1] if before else None
        prev2 = before[-2] if len(before) > 1 else None
        text = token.value
        opened = self.unclosed(before)
        error = self.error

        # "/*" is two valid tokens, so an unclosed block comment fails here.
        for start in (token, prev):
            if (
                start is not None
                and start.value == "/"
                and self.source.startswith("/*", start.start_pos)
            ):
                return error(
                    "LexError",
                    "Unterminated comment",
                    (start.line, start.column, start.column + 2),
                    "This /* comment is never closed. End it with */ .",
                )

        # A closing bracket that has nothing, or the wrong thing, to close.
        if text in _OPENING and token.type != "ESCAPED_STRING":
            if not opened:
                return error(
                    "SyntaxError",
                    f"Unmatched '{text}'",
                    _span(token),
                    f"There is no '{_OPENING[text]}' open here. Remove this '{text}', "
                    f"or add the '{_OPENING[text]}' it belongs to.",
                )
            if _PAIRS[opened[-1].value] != text:
                top = opened[-1]
                return error(
                    "SyntaxError",
                    f"Mismatched '{text}'",
                    _span(token),
                    f"The '{top.value}' on line {top.line} is still open, so it needs "
                    f"a '{_PAIRS[top.value]}' here, not '{text}'.",
                )

        # A keyword in a place it is not allowed ("else { }", "x in xs"). The
        # parser's own view of the last token is used here: a keyword it could
        # not accept was read as a plain name, which the basic lexer would not say.
        for word in (_last_consumed(e), token):
            if word is None or word.value not in keywords():
                continue
            # The offending token itself may come back typed as the keyword.
            if word.type == "CNAME" or word is token:
                message, hint = _KEYWORD_MISUSE.get(
                    word.value,
                    (
                        f"'{word.value}' is a keyword",
                        f"`{word.value}` is part of the language, so it can't be used as a name "
                        "or inside an expression.",
                    ),
                )
                return error("SyntaxError", message, _span(word), hint)

        # Words from other languages ("elif", "let", "int x = 1;", "a and b" ...).
        for word in (prev, token):
            if word is not None and word.type == "CNAME" and word.value in _NOT_PICKLES:
                return error(
                    "SyntaxError",
                    f"Unknown keyword '{word.value}'",
                    _span(word),
                    _NOT_PICKLES[word.value],
                )

        # A mistyped keyword ("whlie x < 3 {", "retrun x;").
        if prev is not None and prev.type == "CNAME" and len(prev.value) >= 3:
            candidates = [k for k in keywords() if len(k) >= 3]
            close = difflib.get_close_matches(prev.value, candidates, n=1, cutoff=0.8)
            if close:
                return error(
                    "SyntaxError",
                    f"Unknown keyword '{prev.value}'",
                    _span(prev),
                    f"Did you mean `{close[0]}`?",
                )

        # "x i32" : the colon between a name and its type is missing.
        if (
            prev is not None
            and prev.type == "CNAME"
            and token.type in ("CNAME", "INT_TYPE")
            and _TYPE_NAMES.fullmatch(text)
            and not _TYPE_NAMES.fullmatch(prev.value)
        ):
            return error(
                "SyntaxError",
                f"Expected ':' between '{prev.value}' and '{text}'",
                _join_span(prev, token),
                f"Parameters and variables are written `name: type`, e.g. `{prev.value}: {text}`.",
            )

        # i++, i--, x += 1 : operators from C-like languages.
        if text == "+" and prev is not None and prev.value == "+":
            name = before[-2].value if prev2 is not None and prev2.type == "CNAME" else "i"
            return error(
                "SyntaxError",
                "'++' is not an operator",
                _join_span(prev, token),
                f"There is no increment operator. Write `{name} = {name} + 1;`.",
            )
        if (
            text == ";"
            and prev is not None and prev.value == "-"
            and prev2 is not None and prev2.value == "-"
        ):
            name = before[-3].value if len(before) > 2 and before[-3].type == "CNAME" else "i"
            return error(
                "SyntaxError",
                "'--' is not an operator",
                _join_span(prev2, prev),
                f"There is no decrement operator. Write `{name} = {name} - 1;`.",
            )
        if text == "=" and prev is not None and prev.value in _ARITHMETIC:
            name = before[-2].value if prev2 is not None and prev2.type == "CNAME" else "x"
            return error(
                "SyntaxError",
                f"'{prev.value}=' is not an operator",
                _join_span(prev, token),
                f"There are no compound assignments. Write "
                f"`{name} = {name} {prev.value} value;`.",
            )
        if text == "&":
            return error(
                "SyntaxError",
                "Unexpected '&'",
                _span(token),
                "'&' is only used in parameter types (`x: &i32`). There is no '&&' operator "
                "yet; nest `if` statements to combine conditions.",
            )
        if (
            token.type == "INT"
            and prev is not None and prev.value == "."
            and prev2 is not None and prev2.type == "INT"
        ):
            return error(
                "SyntaxError",
                "Decimal numbers are not supported",
                _join_span(prev2, token),
                "Pickles only has whole numbers (i8 ... u64) for now.",
            )

        # '=' where a comparison or a plain argument was meant.
        if text == "=" and "{" in expected:
            return error(
                "SyntaxError",
                "'=' inside a condition",
                _span(token),
                "`=` assigns a value. To compare two values use `==`.",
            )
        if text == "=" and ")" in expected and "," in expected:
            return error(
                "SyntaxError",
                "Named arguments are not supported",
                _span(token),
                "Pass arguments by position:  f(1, 2)",
            )

        # Function and block shapes.
        if expected == {":"} and text == "{":
            return error(
                "SyntaxError",
                "A function needs a return type",
                _span(token),
                "Write the type the function returns after the parameters, "
                "or `void` if it returns nothing:\n  name(a: i32): i32 { ... }",
            )
        if expected == {"="} and text == ";" and len(before) >= 3 and before[-2].value == ":":
            name, kind = before[-3].value, before[-1].value
            return error(
                "SyntaxError",
                f"'{name}' needs a starting value",
                _span(token),
                f"A variable is declared together with its value:  {name}: {kind} = 0;",
            )
        if expected == {":"}:
            return error(
                "SyntaxError",
                f"Expected ':' before {_shown(token)}",
                _span(token),
                "A type goes after the name, behind a colon:  name: type",
            )
        if prev is not None and prev.value == "for" and text == "(":
            return error(
                "SyntaxError",
                "'for' does not take parentheses",
                _span(token),
                "Write one of:\n  for i = 0; i < 10; i = i + 1 { ... }\n  for item in items { ... }",
            )
        if "{" in expected:
            if text == ":":
                return error(
                    "SyntaxError",
                    "Blocks use braces, not ':'",
                    _span(token),
                    "Write the body inside braces:  while cond { ... }",
                )
            return error(
                "SyntaxError",
                f"Expected '{{' before {_shown(token)}",
                _span(token),
                "The body of `if`, `else`, `while`, `for`, functions and classes goes "
                "inside braces:\n  while cond { ... }",
            )

        # A separator or terminator that is missing right after `prev`.
        same_line = prev is not None and prev.end_line == token.line
        if (
            prev is not None
            and "," in expected
            and (")" in expected or "]" in expected)
            and token.type in _VALUE_START
            and same_line
        ):
            return error(
                "SyntaxError",
                "Missing ',' between values",
                _just_after(prev),
                "Separate arguments and list items with commas:  f(1, 2)",
            )
        if prev is not None and ";" in expected:
            return error(
                "SyntaxError",
                f"Missing ';' after '{prev.value}'",
                _just_after(prev),
                "Every statement ends with ';'.",
            )
        if prev is not None and opened and _PAIRS[opened[-1].value] in expected:
            top = opened[-1]
            closer = _PAIRS[top.value]
            return error(
                "SyntaxError",
                f"Missing '{closer}'",
                _just_after(prev),
                f"The '{top.value}' on line {top.line} is never closed. Add a '{closer}'.",
            )

        # Nothing specific: say what was found and what would have fit.
        if {"CNAME", "INT"} <= expected and {"if", "while"} <= expected:
            return error(
                "SyntaxError",
                f"Unexpected {_shown(token)}",
                _span(token),
                "A statement starts with a name or a keyword such as `if`, `while`, "
                "`for`, `class` or `return`.",
            )
        if {"CNAME", "INT"} <= expected:
            hint = None
            if prev is not None and prev.value in _ARITHMETIC | {"=", "==", "!=", "<", ">", "<=", ">="}:
                hint = f"'{prev.value}' needs a value on its right-hand side."
            return error(
                "SyntaxError", f"Expected a value, found {_shown(token)}", _span(token), hint
            )
        options = sorted(expected)
        hint = f"Expected {_join([_describe(o) for o in options])} here." if len(options) <= 4 else None
        return error("SyntaxError", f"Unexpected {_shown(token)}", _span(token), hint)

    def end_of_file(self, expected: set[str]) -> PKError:
        before = self.tokens_before(len(self.source))
        prev = before[-1] if before else None
        opened = self.unclosed(before)
        if opened:
            top = opened[-1]
            return self.error(
                "SyntaxError",
                f"Unclosed '{top.value}'",
                _span(top),
                f"The file ends before this '{top.value}' is closed. "
                f"Add a matching '{_PAIRS[top.value]}'.",
            )
        if prev is not None and ";" in expected:
            return self.error(
                "SyntaxError",
                f"Missing ';' after '{prev.value}'",
                _just_after(prev),
                "Every statement ends with ';'.",
            )
        options = sorted(expected)
        hint = f"The file ended where {_join([_describe(o) for o in options])} was expected." if 0 < len(options) <= 4 else None
        span = _just_after(prev) if prev is not None else (1, 1, None)
        return self.error("SyntaxError", "Unexpected end of file", span, hint)


def explain(error: UnexpectedInput, source: str, path: str | None = None) -> PKError:
    """Turn one of Lark's parse/lex exceptions into a ``PKError`` with a hint."""
    diagnoser = _Diagnoser(source, path)
    if isinstance(error, UnexpectedCharacters):
        return diagnoser.lex_error(error)
    if isinstance(error, UnexpectedToken):
        return diagnoser.parse_error(error)
    if isinstance(error, UnexpectedEOF):
        return diagnoser.end_of_file(_as_text(error.expected))
    line = max(getattr(error, "line", 1), 1)
    column = max(getattr(error, "column", 1), 1)
    return PKError("SyntaxError", "Invalid syntax", line, column, None, source, path)
