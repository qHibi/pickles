"""Conditional compilation: ``#(if ...){ ... }`` blocks, resolved before parsing.

    #(if COMPILE_TARGET == "interpreter") {
        sys = __import__("sys");          // Python only
    }
    #(else if COMPILE_TARGET == "lua") {
        ...
    }
    #(else) {
        ...
    }

``COMPILE_TARGET`` is ``"interpreter"`` when a program is run and the target's
name (``"lua"``) when it is compiled. A condition is made of names, "strings",
``==``, ``!=``, ``&&``, ``||``, ``!`` and parentheses. ``if`` / ``else`` can be
written in any case.

The text of every block that is not taken (and of the directive itself) is
replaced by spaces, keeping newlines, so the line and column numbers of the code
that remains do not move and error messages still point at the right place.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from .errors import PKError, did_you_mean

INTERPRETER = "interpreter"

_DIRECTIVE = re.compile(r"#\(\s*(else\s+if|elif|else|if)\b", re.IGNORECASE)
_CONDITION_TOKEN = re.compile(r'\s*(==|!=|&&|\|\||!|\(|\)|"[^"\n]*"|[A-Za-z_]\w*|\S)')


class _Source:
    """The text being processed, with helpers to report errors at a position."""

    def __init__(self, text: str, path: str | None):
        self.text = text
        self.path = path

    def error(self, pos: int, length: int, message: str, hint: str | None = None) -> PKError:
        line = self.text.count("\n", 0, pos) + 1
        column = pos - (self.text.rfind("\n", 0, pos) + 1) + 1
        end = self.text.find("\n", pos)
        end = len(self.text) if end == -1 else end
        end_column = column + max(1, min(length, end - pos))
        return PKError(
            "PreprocessorError", message, line, column, end_column, self.text, self.path, hint
        )

    def skip_string(self, pos: int) -> int:
        """``pos`` is at an opening quote; return the index after the closing one."""
        pos += 1
        while pos < len(self.text) and self.text[pos] not in '"\n':
            pos += 2 if self.text[pos] == "\\" else 1
        return min(pos + 1, len(self.text))

    def skip_trivia(self, pos: int) -> int | None:
        """If a string or comment starts at ``pos``, return where it ends."""
        text = self.text
        if text[pos] == '"':
            return self.skip_string(pos)
        if text.startswith("//", pos):
            end = text.find("\n", pos)
            return len(text) if end == -1 else end
        if text.startswith("/*", pos):
            end = text.find("*/", pos + 2)
            return len(text) if end == -1 else end + 2
        return None

    def matching(self, pos: int, opening: str, closing: str) -> int | None:
        """Index of the bracket closing the one at ``pos``, skipping strings and comments."""
        depth = 0
        while pos < len(self.text):
            end = self.skip_trivia(pos)
            if end is not None:
                pos = end
                continue
            if self.text[pos] == opening:
                depth += 1
            elif self.text[pos] == closing:
                depth -= 1
                if depth == 0:
                    return pos
            pos += 1
        return None


@dataclass
class _Branch:
    start: int           # the '#'
    body_start: int      # just after '{'
    close: int           # the '}'
    taken: bool


def preprocess(
    source: str,
    target: str = INTERPRETER,
    path: str | None = None,
    defines: Mapping[str, str] | None = None,
) -> str:
    """Resolve every ``#(if ...)`` block in ``source`` for ``target``."""
    if "#(" not in source:
        return source
    names = {"COMPILE_TARGET": target, **(defines or {})}
    while True:  # each pass resolves the outermost directives; taken bodies may hold more
        result = _resolve_once(_Source(source, path), names)
        if result == source:
            return result
        source = result


def _resolve_once(src: _Source, names: Mapping[str, str]) -> str:
    text = src.text
    out = list(text)
    pos = 0
    while pos < len(text):
        end = src.skip_trivia(pos)
        if end is not None:
            pos = end
            continue
        if text.startswith("#(", pos):
            pos = _resolve_chain(src, pos, names, out)
            continue
        pos += 1
    return "".join(out)


def _resolve_chain(src: _Source, pos: int, names: Mapping[str, str], out: list[str]) -> int:
    """Handle ``#(if){}`` plus any ``#(else if){}`` / ``#(else){}`` after it."""
    text = src.text
    branches: list[_Branch] = []
    done = False  # a branch has been taken already
    first = True
    while True:
        match = _DIRECTIVE.match(text, pos)
        if match is None:
            if first:
                raise src.error(
                    pos, 2, "Unknown directive",
                    "Directives are `#(if CONDITION){ ... }`, `#(else if CONDITION){ ... }` "
                    "and `#(else){ ... }`.",
                )
            break
        keyword = re.sub(r"\s+", " ", match.group(1).lower())
        if keyword == "elif":
            keyword = "else if"
        if first and keyword != "if":
            raise src.error(
                pos, match.end() - pos, f"'#({keyword})' without an '#(if ...)'",
                "An else block has to follow the '}' of an if block directly.",
            )
        if not first and keyword == "if":
            break  # a new chain starts here

        open_paren = text.index("(", pos)
        close_paren = src.matching(open_paren, "(", ")")
        if close_paren is None:
            raise src.error(pos, 2, "This directive's '(' is never closed", "Add a ')' after the condition.")
        condition = text[match.end():close_paren]

        brace = close_paren + 1
        while brace < len(text) and text[brace] in " \t\r\n":
            brace += 1
        if brace >= len(text) or text[brace] != "{":
            raise src.error(
                close_paren, 1, "Expected '{' after the condition",
                "The code controlled by a directive goes inside braces:  #(if X == \"y\"){ ... }",
            )
        close = src.matching(brace, "{", "}")
        if close is None:
            raise src.error(brace, 1, "This '{' is never closed", "Add a matching '}'.")

        if keyword == "else":
            if condition.strip():
                raise src.error(match.start(), close_paren - pos + 1, "'#(else)' takes no condition",
                                "Write `#(else if CONDITION){` to test something.")
            holds = True
        else:
            holds = _evaluate(src, match.end(), condition, names)
        taken = holds and not done
        done = done or taken
        branches.append(_Branch(pos, brace + 1, close, taken))
        first = False
        pos = close + 1
        after = pos
        while after < len(text) and text[after] in " \t\r\n":
            after += 1
        if keyword == "else" or not text.startswith("#(", after):
            break
        pos = after

    for branch in branches:
        _blank(out, branch.start, branch.body_start)
        _blank(out, branch.close, branch.close + 1)
        if not branch.taken:
            _blank(out, branch.body_start, branch.close)
    return branches[-1].close + 1


def _blank(out: list[str], start: int, end: int) -> None:
    for i in range(start, end):
        if out[i] != "\n":
            out[i] = " "


# ----------------------------------------------------------------- conditions


def _evaluate(src: _Source, offset: int, condition: str, names: Mapping[str, str]) -> bool:
    tokens: list[tuple[str, int]] = []  # (text, position in the file)
    pos = 0
    while pos < len(condition):
        if not condition[pos:].strip():
            break
        match = _CONDITION_TOKEN.match(condition, pos)
        assert match is not None
        tokens.append((match.group(1), offset + match.start(1)))
        pos = match.end()
    if not tokens:
        raise src.error(offset, 1, "This directive has no condition",
                        'Write one, e.g.  #(if COMPILE_TARGET == "lua"){ ... }')
    return bool(_Condition(src, tokens, names).parse())


class _Condition:
    """Recursive-descent parser/evaluator for ``a == "x" && !(b != "y")``."""

    def __init__(self, src: _Source, tokens: list[tuple[str, int]], names: Mapping[str, str]):
        self.src, self.tokens, self.names, self.at = src, tokens, names, 0

    def peek(self) -> str | None:
        return self.tokens[self.at][0] if self.at < len(self.tokens) else None

    def take(self) -> tuple[str, int]:
        token = self.tokens[self.at]
        self.at += 1
        return token

    def fail(self, message: str, hint: str | None = None):
        text, pos = self.tokens[min(self.at, len(self.tokens) - 1)]
        return self.src.error(pos, len(text), message, hint)

    def parse(self):
        value = self.or_()
        if self.peek() is not None:
            raise self.fail(
                f"Unexpected '{self.peek()}' in the condition",
                "Compare with `==`; `=` assigns." if self.peek() == "=" else "Combine conditions with && or ||.",
            )
        return value

    def or_(self):
        value = self.and_()
        while self.peek() == "||":
            self.take()
            right = self.and_()
            value = bool(value) or bool(right)
        return value

    def and_(self):
        value = self.not_()
        while self.peek() == "&&":
            self.take()
            right = self.not_()
            value = bool(value) and bool(right)
        return value

    def not_(self):
        if self.peek() == "!":
            self.take()
            return not self.not_()
        return self.comparison()

    def comparison(self):
        left = self.primary()
        if self.peek() in ("==", "!="):
            op = self.take()[0]
            right = self.primary()
            return (left == right) if op == "==" else (left != right)
        return left

    def primary(self):
        if self.peek() is None:
            raise self.fail("The condition ends too early", 'Write a value, e.g.  COMPILE_TARGET == "lua"')
        text, pos = self.take()
        if text == "(":
            value = self.or_()
            if self.peek() != ")":
                raise self.fail("Expected ')' in the condition")
            self.take()
            return value
        if text.startswith('"'):
            return text[1:-1]
        if re.fullmatch(r"[A-Za-z_]\w*", text):
            if text in self.names:
                return self.names[text]
            raise self.src.error(
                pos, len(text), f"Unknown name '{text}' in the condition",
                did_you_mean(text, self.names, "`") or f"The names are: {', '.join(self.names)}.",
            )
        raise self.src.error(
            pos, len(text), f"Unexpected '{text}' in the condition",
            "Compare with `==`; `=` assigns." if text == "=" else None,
        )
