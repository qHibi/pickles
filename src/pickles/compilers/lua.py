"""The Lua target: ``compile file.pk -target lua``.

The output is one self-contained file for Lua 5.3 or newer: it embeds
``lua_runtime.lua`` (arithmetic, lists, display, classes) and then the program.

How pickles maps onto Lua
  * numbers are Lua integers wrapped to 32 bits; ``/`` and ``%`` round toward zero
  * lists are ``{n = length, ...}`` tables, ``void`` is ``nil``
  * classes are tables, instances have their class as metatable, ``super.f(x)``
    becomes ``Parent.f(self, x)``
  * scopes become ``do ... end`` blocks; a scope that declares a function or a
    class gets its names declared up front (``local a, b``) so closures see names
    that are assigned later, as they do in the interpreter
  * ``continue`` is a ``goto`` to a label at the end of the loop body

Modules: ``use "./x"`` becomes ``require("x")``, and every module the program uses
is compiled to a file of its own next to the output (``pickles_runtime.lua`` too,
so all of them share one runtime). A program with no ``use`` is a single file.

``__import__`` is Python only, so it is a CompileError here. Library code that
needs both targets says so with the preprocessor (see preprocess.py), and can
write Lua directly with ``__lua("...")``:

    #(if COMPILE_TARGET == "lua"){
        exit(code: i32): void { __lua("os.exit(code)"); }
    }

Types are not checked at run time: the compiled program trusts the declarations.
"""

from __future__ import annotations

from pathlib import Path

from lark import Token, Tree

import re

from ..interpreter import decode_string
from ..modules import STDLIB_DIR, binding_name
from ..prelude import BUILTINS
from ..syntax import keywords
from ..values import transform
from .base import Compiler, Emitter, register

RUNTIME_FILE = "pickles_runtime.lua"     # what compiled programs require
RUNTIME_SOURCE = "lua_runtime.lua"        # where that text lives, next to this file

LUA_KEYWORDS = frozenset(
    "and break do else elseif end false for function goto if in local nil not or "
    "repeat return then true until while".split()
)
BUILTIN_NAMES = frozenset(b.name for b in BUILTINS)

COMPARISONS = {"eq": "==", "neq": "~=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
NUMERIC_ONLY = {"sub": "-", "mul": "*"}
LOOPS = ("while_stmt", "for_stmt", "foreach_stmt")


def name_of(name: str | Token) -> str:
    """A pickles name as a Lua name (Lua keywords and our runtime table are taken)."""
    name = str(name)
    return name + "_" if name in LUA_KEYWORDS or name == "__pk" else name


def lua_string(text: str) -> str:
    out = []
    for ch in text:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ord(ch) < 32 or ord(ch) == 127:
            out.append(f"\\{ord(ch):03d}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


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


@register
class LuaCompiler(Compiler):
    name = "lua"
    extension = ".lua"
    description = "Lua 5.3+ (one file; `use` becomes require and adds a file per module)"

    def translate(self, tree: Tree) -> Emitter:
        """The program's statements as Lua (no header, no runtime)."""
        self.out = Emitter()
        self.scope = Scope()
        self.loops: list[int] = []      # ids of the enclosing loops of this function
        self.loop_count = 0
        self.function_depth = 0
        self.parent_class: str | None = None  # Lua expression for the superclass inside a method
        self.block_body(tree.children)
        return self.out

    def compile(self, tree: Tree) -> str:
        body = self.translate(tree)
        runtime = (Path(__file__).parent / RUNTIME_SOURCE).read_text()
        out = Emitter()
        out.line("-- Generated by pickles (lua target). Needs Lua 5.3 or newer.")
        if self.session.units:
            # Modules are separate files, so the runtime has to be one shared file too.
            self.session.files[RUNTIME_FILE] = runtime
            out.line('local __dir = (arg and arg[0] or ""):match("^(.*)[/\\\\]") or "."')
            out.line('package.path = __dir .. "/?.lua;" .. package.path')
            out.line(f'local __pk = require("{RUNTIME_FILE.removesuffix(".lua")}")')
        else:
            out.line("local __pk = (function()")
            out.lines.extend(runtime.rstrip("\n").splitlines())
            out.line("end)()")
        out.line()
        out.lines.extend(body.lines)
        return out.text()

    def compile_module(self, tree: Tree, path: Path) -> str:
        body = self.translate(tree)
        out = Emitter()
        out.line(f"-- Generated by pickles (lua target) from {path.name}.")
        out.line(f'local __pk = require("{RUNTIME_FILE.removesuffix(".lua")}")')
        out.line()
        out.lines.extend(body.lines)
        out.line()
        # Readers get the module's names as they are *now* (a function in the module
        # may change one later), so each name is read through a getter.
        out.line(f"return __pk.module({lua_string(path.stem)}, {{")
        with out.indented():
            for name in sorted(self.scope.names):
                out.line(f"[{lua_string(name)}] = function() return {name_of(name)} end,")
        out.line("})")
        return out.text()

    def module_file(self, path: Path) -> str:
        """``lib/shapes.pk`` is written to ``lib/shapes.lua`` and required as ``lib.shapes``."""
        root = self.session.root
        if path.is_relative_to(STDLIB_DIR):
            relative = Path("pickles_stdlib") / path.relative_to(STDLIB_DIR)
        elif path.is_relative_to(root):
            relative = path.relative_to(root)
        else:  # outside the program's folder, e.g. use "../shared/x"
            relative = Path("external") / f"{len(self.session.units)}_{path.stem}"
        parts = [re.sub(r"[^A-Za-z0-9_]", "_", part) for part in relative.with_suffix("").parts]
        return "/".join(parts) + self.extension

    @staticmethod
    def require_name(file: str) -> str:
        return file.removesuffix(".lua").replace("/", ".")

    # ------------------------------------------------------------------ blocks

    def block_body(self, statements) -> None:
        """Emit statements in the current scope, declaring hoisted names first."""
        if has_closure(statements):
            names = self.defined_names(statements)
            if names:
                self.out.line("local " + ", ".join(name_of(n) for n in names))
                self.scope.names.update(names)
        for statement in statements:
            self.statement(statement)

    def defined_names(self, statements) -> list[str]:
        found: list[str] = []
        for s in statements:
            if s.data == "use_stmt":
                name = self.use_binding(s)
                self.scope.modules.add(name)
            elif s.data in ("assign", "fn_decl", "class_decl"):
                name = str(s.children[0])
            elif s.data == "assign_implied":
                name = str(s.children[0])
                if self.scope.visible(name):
                    continue
            else:
                continue
            if name not in found:
                found.append(name)
        return found

    def scoped(self, statements, declare: tuple[str, ...] = ()) -> None:
        """Emit ``statements`` inside a new pickles scope (no Lua block is opened)."""
        outer = self.scope
        self.scope = Scope(outer)
        self.scope.names.update(declare)
        try:
            with self.out.indented():
                self.block_body(statements)
        finally:
            self.scope = outer

    # -------------------------------------------------------------- statements

    def use_binding(self, node: Tree) -> str:
        """The name ``use "x" as name;`` gives the module (checked like the interpreter does)."""
        spec_token, alias = node.children
        spec = decode_string(spec_token)
        name = str(alias) if alias is not None else binding_name(spec)
        if not name.isidentifier() or name in keywords():
            raise self.error(
                node,
                f"{name!r} cannot be used as a name",
                f'Choose a name for the module yourself:  use "{spec}" as my_module;',
            )
        return name

    def stmt_use_stmt(self, node: Tree) -> None:
        name = self.use_binding(node)
        path = self.import_module(node, decode_string(node.children[0]))
        required = self.require_name(self.session.units[path])
        self.scope.modules.add(name)
        self.define(name, f"require({lua_string(required)})")

    def stmt_assign(self, node: Tree) -> None:
        name, _type, expr = node.children
        value = self.expression(expr)
        self.define(str(name), value)

    stmt_clause_decl = stmt_assign

    def define(self, name: str, value: str) -> None:
        if name in self.scope.names:
            self.out.line(f"{name_of(name)} = {value}")
        else:
            self.scope.names.add(name)
            self.out.line(f"local {name_of(name)} = {value}")

    def stmt_assign_implied(self, node: Tree) -> None:
        name, expr = node.children
        value = self.expression(expr)
        if self.scope.visible(str(name)):
            self.out.line(f"{name_of(name)} = {value}")
        else:
            self.define(str(name), value)

    stmt_clause_assign = stmt_assign_implied

    def stmt_attr_assign(self, node: Tree) -> None:
        target, name, expr = node.children
        self.statement_text(f"{self.prefix(target)}.{name_of(name)} = {self.expression(expr)}")

    def stmt_index_assign(self, node: Tree) -> None:
        target, index, expr = node.children
        self.out.line(
            f"__pk.setindex({self.expression(target)}, {self.expression(index)}, {self.expression(expr)})"
        )

    def stmt_expr_stmt(self, node: Tree) -> None:
        expr = node.children[0]
        text = self.expression(expr)
        pasted = isinstance(expr, Tree) and expr.data == "call" and str(expr.children[0]) == "__lua"
        if isinstance(expr, Tree) and expr.data in ("call", "method_call") and not pasted:
            self.statement_text(text)
        else:
            self.out.line(f"do local _ = {text} end")

    def statement_text(self, text: str) -> None:
        # a line starting with "(" would be read as a call on the previous line
        self.out.line((";" if text.startswith("(") else "") + text)

    def stmt_return_stmt(self, node: Tree) -> None:
        if self.function_depth == 0:
            raise self.error(node, "'return' outside of a function")
        (expr,) = node.children
        self.out.line("do return end" if expr is None else f"do return {self.expression(expr)} end")

    def stmt_break_stmt(self, node: Tree) -> None:
        if not self.loops:
            raise self.error(node, "'break' used outside of a loop")
        self.out.line("break")

    def stmt_continue_stmt(self, node: Tree) -> None:
        if not self.loops:
            raise self.error(node, "'continue' used outside of a loop")
        self.out.line(f"goto __continue_{self.loops[-1]}")

    # ------------------------------------------------------------ control flow

    def condition(self, node) -> str:
        if isinstance(node, Tree) and (node.data in COMPARISONS or node.data in ("true", "false")):
            return self.expression(node)
        return f"__pk.truthy({self.expression(node)})"

    def stmt_if_stmt(self, node: Tree) -> None:
        condition, body, *branches = node.children
        self.out.line(f"if {self.condition(condition)} then")
        self.scoped(body.children)
        for branch in branches:
            if branch.data == "else_stmt":
                self.out.line("else")
                self.scoped(branch.children[0].children)
            else:
                self.out.line(f"elseif {self.condition(branch.children[0])} then")
                self.scoped(branch.children[1].children)
        self.out.line("end")

    def loop_body(self, body: Tree, declare: tuple[str, ...] = (), after=None) -> None:
        """The body of a loop, with ``continue`` support and an optional step after it."""
        self.loop_count += 1
        label = self.loop_count
        wrap = after is not None or contains_continue(body)
        self.loops.append(label)
        try:
            if wrap:
                with self.out.indented():
                    self.out.line("do")
                    self.scoped(body.children, declare)
                    self.out.line("end")
                    if contains_continue(body):
                        self.out.line(f"::__continue_{label}::")
                    if after is not None:
                        after()
            else:
                self.scoped(body.children, declare)
        finally:
            self.loops.pop()

    def stmt_while_stmt(self, node: Tree) -> None:
        condition, body = node.children
        self.out.line(f"while {self.condition(condition)} do")
        self.loop_body(body)
        self.out.line("end")

    def stmt_for_stmt(self, node: Tree) -> None:
        initialiser, condition, step, body = node.children
        self.out.line("do")
        outer = self.scope
        self.scope = Scope(outer)  # holds the loop variable
        try:
            with self.out.indented():
                self.statement(initialiser)
                self.out.line(f"while {self.condition(condition)} do")
                self.loop_body(body, after=lambda: self.step(step))
                self.out.line("end")
        finally:
            self.scope = outer
        self.out.line("end")

    def step(self, node: Tree) -> None:
        self.statement(node)

    def stmt_foreach_stmt(self, node: Tree) -> None:
        name, iterable, body = node.children
        self.out.line(f"for __k, {name_of(name)} in __pk.iter({self.expression(iterable)}) do")
        self.loop_body(body, declare=(str(name),))
        self.out.line("end")

    # ------------------------------------------------- functions and classes

    def parameters(self, params_node) -> list[str]:
        # `&type` parameters behave like plain ones in the interpreter, so they do here
        return [] if params_node is None else [str(p.children[0]) for p in params_node.children]

    def function_body(self, header: str, params: list[str], body: Tree) -> None:
        """Emit ``header(params) ... end`` with a fresh function scope."""
        self.out.line(f"{header}({', '.join(name_of(p) for p in params)})")
        outer_scope, outer_loops = self.scope, self.loops
        self.scope, self.loops = Scope(outer_scope), []
        self.scope.names.update(params)
        self.function_depth += 1
        try:
            with self.out.indented():
                self.block_body(body.children)
        finally:
            self.function_depth -= 1
            self.scope, self.loops = outer_scope, outer_loops
        self.out.line("end")

    def stmt_fn_decl(self, node: Tree) -> None:
        name, params_node, _return_type, body = node.children
        name = str(name)
        params = self.parameters(params_node)
        if name in self.scope.names:
            header = f"{name_of(name)} = function"
        else:
            self.scope.names.add(name)
            header = f"local function {name_of(name)}"
        self.function_body(header, params, body)

    def stmt_class_decl(self, node: Tree) -> None:
        name, parent_node, *members = node.children
        name = str(name)

        parent = "nil"
        if parent_node is not None:
            parts = [str(p) for p in parent_node.children]
            parent = ".".join(name_of(part) for part in parts)  # Animal or animals.Animal

        already = name in self.scope.names
        self.scope.names.add(name)
        lua_name = name_of(name)
        self.out.line(f"{'' if already else 'local '}{lua_name} = __pk.class({lua_string(name)}, {parent}, {{")
        with self.out.indented():
            for member in members:
                if member.data != "field_decl":
                    continue
                field, _type, default = member.children
                if default is None:
                    self.out.line(f"{{{lua_string(str(field))}}},")
                else:
                    self.out.line(
                        f"{{{lua_string(str(field))}, function() return {self.expression(default)} end}},"
                    )
        self.out.line("})")

        outer_parent = self.parent_class
        self.parent_class = None if parent_node is None else parent
        try:
            for member in members:
                if member.data == "fn_decl":
                    method, params_node, _rt, body = member.children
                    self.function_body(
                        f"function {lua_name}.{name_of(method)}",
                        ["self", *self.parameters(params_node)],
                        body,
                    )
        finally:
            self.parent_class = outer_parent

    # ------------------------------------------------------------- expressions

    def token_INT(self, token: Token) -> str:
        return str(transform("i32", int(token)))

    def token_ESCAPED_STRING(self, token: Token) -> str:
        return lua_string(decode_string(token))

    def token_CNAME(self, token: Token) -> str:
        name = str(token)
        if name == "super" and self.parent_class is not None and not self.scope.visible(name):
            raise self.error(token, "'super' can only be used as super.method(...)")
        if name == "__lua" and not self.scope.visible(name):
            raise self.error(token, "__lua has to be called with a string:  __lua(\"os.exit(1)\")")
        if name in BUILTIN_NAMES and not self.scope.visible(name):
            if name == "__import__":
                raise self.unsupported(
                    token,
                    "__import__ (it loads Python modules)",
                    'Keep it out of the compiled program with the preprocessor:\n'
                    '  #(if COMPILE_TARGET == "interpreter"){ ... }',
                )
            return f"__pk.{name}"
        return name_of(name)

    def expr_true(self, node: Tree) -> str:
        return "true"

    def expr_false(self, node: Tree) -> str:
        return "false"

    def is_number(self, node) -> bool:
        """Is this expression certainly a number (so ``+`` need not check)?"""
        if isinstance(node, Token):
            return node.type == "INT"
        if node.data in ("sub", "mul", "div", "mod", "neg"):
            return True
        if node.data == "call":
            name = node.children[0]
            return str(name) == "len" and not self.scope.visible("len")
        return False

    def binary(self, node: Tree) -> str:
        left, right = (self.expression(c) for c in node.children)
        op = node.data
        if op in COMPARISONS:
            return f"({left} {COMPARISONS[op]} {right})"
        if op in NUMERIC_ONLY:
            return f"__pk.wrap({left} {NUMERIC_ONLY[op]} {right})"
        if op == "add":
            if any(self.is_number(c) for c in node.children):
                return f"__pk.wrap({left} + {right})"
            return f"__pk.add({left}, {right})"
        return f"__pk.{op}({left}, {right})"  # div, mod

    expr_eq = expr_neq = expr_lt = expr_le = expr_gt = expr_ge = binary
    expr_add = expr_sub = expr_mul = expr_div = expr_mod = binary

    def expr_neg(self, node: Tree) -> str:
        (operand,) = node.children
        if isinstance(operand, Token) and operand.type == "INT":
            return f"({transform('i32', -int(operand))})"
        return f"__pk.wrap(-{self.expression(operand)})"

    def arguments(self, args_node) -> str:
        if args_node is None:
            return ""
        parts = []
        for arg in args_node.children:
            text = self.expression(arg)
            # a call that returns nothing must still count as one argument (`nil`)
            if isinstance(arg, Tree) and arg.data in ("call", "method_call"):
                text = f"({text})"
            parts.append(text)
        return ", ".join(parts)

    def expr_list(self, node: Tree) -> str:
        args = self.arguments(node.children[0])
        count = 0 if node.children[0] is None else len(node.children[0].children)
        return f"__pk.list({{n = {count}{', ' if args else ''}{args}}})"

    def expr_index(self, node: Tree) -> str:
        target, index = node.children
        return f"__pk.index({self.expression(target)}, {self.expression(index)})"

    def prefix(self, node) -> str:
        """An expression that can be followed by ``.name`` or ``:name(...)``."""
        text = self.expression(node)
        simple = isinstance(node, Token) and node.type == "CNAME"
        simple = simple or (isinstance(node, Tree) and node.data in ("attr", "call", "method_call", "index", "list"))
        return text if simple else f"({text})"

    def expr_attr(self, node: Tree) -> str:
        target, name = node.children
        return f"{self.prefix(target)}.{name_of(name)}"

    def expr_call(self, node: Tree) -> str:
        name, args = node.children
        if str(name) == "__lua" and not self.scope.visible("__lua"):
            return self.native(node, args)
        return f"{self.expression(name)}({self.arguments(args)})"

    def native(self, node: Tree, args: Tree | None) -> str:
        """``__lua("expression")``: Lua source pasted into the output as an expression."""
        parts = [] if args is None else args.children
        if len(parts) != 1 or not (isinstance(parts[0], Token) and parts[0].type == "ESCAPED_STRING"):
            raise self.error(
                node,
                "__lua takes one string literal",
                'The text is pasted into the Lua output as an expression:  __lua("os.exit(1)")',
            )
        return f"({decode_string(parts[0])})"

    def expr_method_call(self, node: Tree) -> str:
        target, name, args = node.children
        arguments = self.arguments(args)
        if isinstance(target, Token) and str(target) == "super" and not self.scope.visible("super"):
            if self.parent_class is None:
                raise self.error(target, "'super' used in a class with no parent")
            return f"{self.parent_class}.{name_of(name)}(self{', ' if arguments else ''}{arguments})"
        if isinstance(target, Token) and self.scope.is_module(str(target)):
            return f"{name_of(target)}.{name_of(name)}({arguments})"  # a module is not `self`
        return f"{self.prefix(target)}:{name_of(name)}({arguments})"
