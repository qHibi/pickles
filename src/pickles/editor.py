
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Callable, Optional

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.lexers import PygmentsLexer
from pygments.styles import get_style_by_name
from prompt_toolkit.styles.pygments import style_from_pygments_cls

MOCHA = style_from_pygments_cls(
    get_style_by_name("catppuccin-mocha")
)

from .highlighter import PicklesLexer


def has_unclosed_constructs(source: str) -> bool:
    """
    Basic language-independent incomplete-input detector.

    Detects:
    - Unclosed parentheses, brackets and braces.
    - Unclosed single/double quoted strings.
    - Unclosed triple-quoted strings.
    - Trailing escape characters.
    """

    brackets = {
        ")": "(",
        "]": "[",
        "}": "{",
    }

    stack = []
    quote = None
    triple = False
    escaped = False

    i = 0

    while i < len(source):
        char = source[i]

        if quote is not None:
            if escaped:
                escaped = False
                i += 1
                continue

            if char == "\\":
                escaped = True
                i += 1
                continue

            if triple:
                if source[i:i + 3] == quote * 3:
                    quote = None
                    triple = False
                    i += 3
                    continue
            elif char == quote:
                quote = None

            i += 1
            continue

        if char in ("'", '"'):
            quote = char
            triple = source[i:i + 3] == char * 3

            if triple:
                i += 3
            else:
                i += 1

            continue

        if char in "([{":
            stack.append(char)

        elif char in ")]}":
            if stack and stack[-1] == brackets[char]:
                stack.pop()
            else:
                # A mismatched closing bracket is a syntax error,
                # not necessarily an incomplete expression.
                return False

        i += 1

    if quote is not None or stack:
        return True

    # Explicit line continuation.
    return source.rstrip().endswith("\\")


class CodeEditor:
    def __init__(
        self,
        *,
        history_file: Optional[str] = None,
        is_incomplete: Optional[Callable[[str], bool]] = None,
        prompt: str = ">>> ",
        continuation: str = "... ",
        multiline: bool = True,
    ):
        if sys.platform != "linux":
            raise OSError("CodeEditor only supports Linux.")

        self.prompt_text = prompt
        self.continuation = continuation
        self.multiline = multiline

        self.is_incomplete = (
            is_incomplete or has_unclosed_constructs
        )

        if history_file is None:
            history_file = (
                Path.home()
                / ".local"
                / "state"
                / "code_editor"
                / "history"
            )

        self.history_path = Path(history_file).expanduser()
        self.history_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.history = FileHistory(str(self.history_path))

        self.bindings = self._create_bindings()

        self.session = PromptSession(
            lexer=PygmentsLexer(PicklesLexer),
            history=self.history,
            key_bindings=self.bindings,
            multiline=True,
            prompt_continuation=self.continuation,
            complete_while_typing=False,
            style=MOCHA
        )

    def _create_bindings(self):
        bindings = KeyBindings()

        @bindings.add("enter")
        def handle_enter(event):
            buffer = event.current_buffer
            source = buffer.text

            if not source.strip():
                buffer.validate_and_handle()
                return

            if self.is_incomplete(source):
                buffer.insert_text("\n")
            else:
                buffer.validate_and_handle()

        @bindings.add("c-j")
        def force_newline(event):
            """Ctrl+J always inserts a newline."""
            event.current_buffer.insert_text("\n")

        @bindings.add("escape", "enter")
        def force_submit(event):
            """Escape + Enter submits regardless of completeness."""
            event.current_buffer.validate_and_handle()

        @bindings.add("c-c")
        def interrupt(event):
            """Clear current input."""
            event.current_buffer.reset()

        return bindings

    def read(self) -> str:
        """
        Read a complete code block.

        Returns:
            The entered source code as a string.

        Raises:
            KeyboardInterrupt: When Ctrl+C is pressed.
            EOFError: When Ctrl+D is pressed on empty input.
        """

        return self.session.prompt(
            self.prompt_text,
            prompt_continuation=self.continuation,
        )

    def __call__(self) -> str:
        return self.read()
