"""The tree-walking interpreter.

``Program`` runs a parse tree. Statements are handled by ``exec_<rule>``
methods and expressions by ``eval_<rule>`` methods, named after the rules in
``grammar.lark``.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from lark import Token, Tree

from .environment import Environment
from .errors import Fault, PKError
from .interop import PyObject
from .modules import binding_name, display_path, resolve_module
from .objects import (
    BoundMethod,
    Builtin,
    Field,
    Function,
    Instance,
    Module,
    Parameter,
    PKClass,
    SuperProxy,
)
from .prelude import install_builtins
from .signals import BreakSignal, ContinueSignal, ControlFlow, ReturnSignal
from .syntax import keywords, parse
from .typecheck import accepts
from .values import Bool, List, Null, Number, PKObject, Str

BINARY_OPERATORS = {
    "add": "+",
    "sub": "-",
    "mul": "*",
    "div": "/",
    "mod": "%",
    "eq": "==",
    "neq": "!=",
    "gt": ">",
    "ge": ">=",
    "lt": "<",
    "le": "<=",
}

MAX_CALL_DEPTH = 400


class Program:
    def __init__(self, source: str = "", path: str | None = None, directory: Path | None = None):
        # Which file is running: its text and name (shown under error messages)
        # and its folder (where a relative ``use "./x"`` is looked up).
        self.source = source
        self.source_path = path
        self.source_dir = Path(directory) if directory is not None else Path.cwd()

        # Builtins live one scope above the program's own names, so a module's
        # scope holds exactly what that module defined.
        self.builtins = Environment()
        install_builtins(self.builtins)
        self.globals = Environment(self.builtins)
        self.env = self.globals  # the scope code is currently running in
        self.call_depth = 0

        self.modules: dict[Path, Module] = {}  # loaded modules, by file
        self.loading: list[Path] = []          # modules being loaded right now

    # ------------------------------------------------------------------ running

    def run(self, tree: Tree) -> None:
        """Execute a whole parsed program."""
        try:
            for statement in tree.children:
                self.execute(statement)
        except ControlFlow as signal:
            raise self._stray_signal(signal) from None

    def error(
        self, node: Token | Tree, name: str, message: str, hint: str | None = None
    ) -> PKError:
        return PKError.at(node, name, message, self.source, self.source_path, hint)

    def origin(self) -> tuple:
        """Which file is running, in the form a Function remembers it."""
        return self.source, self.source_path, self.source_dir

    def _set_origin(self, origin: tuple) -> None:
        self.source, self.source_path, self.source_dir = origin

    def _stray_signal(self, signal: ControlFlow) -> PKError:
        """A return/break/continue that reached somewhere it makes no sense."""
        if isinstance(signal, ReturnSignal):
            return self.error(signal.node, "ReturnError", "Returned outside of function")
        if isinstance(signal, BreakSignal):
            return self.error(signal.node, "BreakError", "'break' used outside of a loop")
        return self.error(signal.node, "ContinueError", "'continue' used outside of a loop")

    # ---------------------------------------------------------------- dispatch

    def execute(self, node: Tree) -> None:
        self._located(node, getattr(self, f"exec_{node.data}"))

    def evaluate(self, node: Token | Tree) -> PKObject:
        if isinstance(node, Token):
            return self._evaluate_token(node)
        if node.data in BINARY_OPERATORS:
            return self._located(node, self.eval_binary)
        return self._located(node, getattr(self, f"eval_{node.data}"))

    def _located(self, node: Tree, handler):
        """Run ``handler(node)``, pinning any Fault to this node's position.

        Handlers nest, so the innermost node that sees a Fault locates it.
        """
        try:
            return handler(node)
        except Fault as fault:
            raise self.error(node, fault.error_name, fault.message, fault.hint) from None

    def _evaluate_token(self, token: Token) -> PKObject:
        match token.type:
            case "INT":
                return Number("i32", int(token))
            case "ESCAPED_STRING":
                return Str(_decode_string(token))
            case "CNAME":
                return self._lookup(token)
        raise AssertionError(f"Unexpected token type: {token.type}")

    def _lookup(self, name: Token) -> PKObject:
        variable = self.env.lookup(str(name))
        if variable is None:
            raise self.error(
                name,
                "ReferenceError",
                f"Variable: {str(name)!r} has not been initialized yet",
            )
        return variable.value

    @contextmanager
    def using(self, env: Environment):
        """Run code in ``env``, restoring the previous scope afterwards."""
        previous = self.env
        self.env = env
        try:
            yield
        finally:
            self.env = previous

    def run_block(self, block: Tree, env: Environment | None = None) -> None:
        """Run a ``{ ... }`` block in a fresh scope (or in ``env`` if given)."""
        with self.using(Environment(self.env) if env is None else env):
            for statement in block.children:
                self.execute(statement)

    # ------------------------------------------------------------------ modules

    def exec_use_stmt(self, node: Tree) -> None:
        spec_token, alias = node.children
        spec = _decode_string(spec_token)

        name = str(alias) if alias is not None else binding_name(spec)
        if not name.isidentifier() or name in keywords():
            raise Fault(
                "ImportError",
                f"{name!r} cannot be used as a name",
                f'Choose a name for the module yourself:  use "{spec}" as my_module;',
            )

        path = resolve_module(spec, self.source_dir)
        self.env.define(name, "module", self.load_module(path))

    def load_module(self, path: Path) -> Module:
        """Run the file at ``path`` once and return what it defined.

        A module has a scope of its own, so it cannot see (or clobber) the names
        of the file that uses it. Using a module again gives back the same
        ``Module``; its code does not run a second time.
        """
        if path in self.modules:
            return self.modules[path]
        if path in self.loading:
            cycle = [*self.loading[self.loading.index(path):], path]
            raise Fault(
                "ImportError",
                "Circular import: " + " -> ".join(p.name for p in cycle),
                "Two modules cannot use each other. Move what they share into a third "
                "module that both of them use.",
            )

        shown = display_path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise Fault("ImportError", f"Cannot read {shown}: {error}") from None
        tree = parse(text, shown)  # a syntax error here names the module's file

        env = Environment(self.builtins)
        caller = self.origin()
        self.loading.append(path)
        self._set_origin((text, shown, path.parent))
        try:
            with self.using(env):
                for statement in tree.children:
                    self.execute(statement)
        except ControlFlow as signal:
            raise self._stray_signal(signal) from None
        finally:
            self.loading.pop()
            self._set_origin(caller)

        module = Module(path.stem, path, env)
        self.modules[path] = module
        return module

    # -------------------------------------------------------------- assignments

    def exec_assign(self, node: Tree) -> None:
        name, type_token, expr = node.children
        declared = str(type_token)
        value = self.evaluate(expr)
        if not accepts(declared, value):
            raise Fault(
                "MismatchedTypes",
                f"Cannot assign {value.type_label()} to {str(name)!r} declared as {declared}",
            )
        self.env.define(str(name), declared, value)

    def exec_assign_implied(self, node: Tree) -> None:
        name, expr = node.children
        value = self.evaluate(expr)

        variable = self.env.lookup(str(name))
        if variable is None:
            self.env.define(str(name), value.type, value)
            return
        if not accepts(variable.type, value):
            raise Fault(
                "MismatchedTypes",
                f"Cannot assign {value.type_label()} to {str(name)!r} of type {variable.type}",
            )
        variable.value = value

    # the two kinds of initialiser a C-style ``for`` accepts
    exec_clause_decl = exec_assign
    exec_clause_assign = exec_assign_implied

    def exec_attr_assign(self, node: Tree) -> None:
        target_node, name, expr = node.children
        target = self.evaluate(target_node)
        value = self.evaluate(expr)
        target.set_attribute(str(name), value)  # values that can't be set say so

    def exec_index_assign(self, node: Tree) -> None:
        target_node, index_node, expr = node.children
        target = self.evaluate(target_node)
        index = self.evaluate(index_node)
        target.set_item(index, self.evaluate(expr))

    def exec_expr_stmt(self, node: Tree) -> None:
        self.evaluate(node.children[0])

    # ------------------------------------------------------------- control flow

    def exec_if_stmt(self, node: Tree) -> None:
        condition, body, *other_branches = node.children
        if self.evaluate(condition).truthy():
            self.run_block(body)
            return
        for branch in other_branches:
            if branch.data == "else_stmt":
                self.run_block(branch.children[0])
                return
            condition, body = branch.children
            if self.evaluate(condition).truthy():
                self.run_block(body)
                return

    def exec_while_stmt(self, node: Tree) -> None:
        condition, body = node.children
        while self.evaluate(condition).truthy():
            try:
                self.run_block(body)
            except BreakSignal:
                break
            except ContinueSignal:
                continue

    def exec_for_stmt(self, node: Tree) -> None:
        initialiser, condition, step, body = node.children
        with self.using(Environment(self.env)):  # holds the loop variable
            self.execute(initialiser)
            while self.evaluate(condition).truthy():
                try:
                    self.run_block(body)
                except BreakSignal:
                    break
                except ContinueSignal:
                    pass  # still has to run the step below
                self.execute(step)

    def exec_foreach_stmt(self, node: Tree) -> None:
        name, iterable_node, body = node.children
        iterable = self.evaluate(iterable_node)
        for item in self.iterate(iterable, iterable_node):
            scope = Environment(self.env)
            scope.define(str(name), item.type, item)
            try:
                self.run_block(body, scope)
            except BreakSignal:
                break
            except ContinueSignal:
                continue

    def iterate(self, value: PKObject, node: Token | Tree) -> Iterator[PKObject]:
        """Yield the items of anything a ``for ... in`` loop can walk over.

        Built-in values iterate themselves. An instance is iterable if its class
        has ``iter()`` (returning something iterable), or is itself an iterator;
        an iterator is any object with ``has_next()`` and ``next()`` methods.

        ``node`` is the expression being iterated, where "not iterable" errors
        are reported.
        """
        if not isinstance(value, Instance):
            try:
                yield from value.iterate()
            except Fault as fault:
                raise self.error(node, fault.error_name, fault.message) from None
            return

        iterator = value
        if value.cls.find_method("iter") is not None:
            iterator = self.call_method(value, "iter", [])
            if not isinstance(iterator, Instance):  # e.g. iter() returned a list
                yield from self.iterate(iterator, node)
                return

        for required in ("has_next", "next"):
            if iterator.cls.find_method(required) is None:
                raise self.error(
                    node,
                    "IterationError",
                    f"{value.type_label()!r} is not iterable: it needs iter(), "
                    "or has_next() and next()",
                )
        while self.call_method(iterator, "has_next", []).truthy():
            yield self.call_method(iterator, "next", [])

    def exec_return_stmt(self, node: Tree) -> None:
        (expr,) = node.children
        value = Null() if expr is None else self.evaluate(expr)
        raise ReturnSignal(node, value)

    def exec_break_stmt(self, node: Tree) -> None:
        raise BreakSignal(node)

    def exec_continue_stmt(self, node: Tree) -> None:
        raise ContinueSignal(node)

    # ------------------------------------------------- functions and classes

    def exec_fn_decl(self, node: Tree) -> None:
        function = self.make_function(node)
        self.env.define(function.name, "function", function)

    def make_function(self, node: Tree, owner: PKClass | None = None) -> Function:
        name, params_node, return_type, body = node.children
        params = (
            []
            if params_node is None
            else [Parameter(str(p.children[0]), str(p.children[1])) for p in params_node.children]
        )
        function = Function(str(name), params, str(return_type), body, self.env, owner)
        function.origin = self.origin()
        return function

    def exec_class_decl(self, node: Tree) -> None:
        name, parent_node, *members = node.children

        parent = None
        if parent_node is not None:
            first, *rest = parent_node.children
            parent = self._lookup(first)
            for part in rest:  # extends module.Class
                parent = self._attribute(parent, str(part))
            if not isinstance(parent, PKClass):
                dotted = ".".join(str(part) for part in parent_node.children)
                raise self.error(parent_node, "ClassError", f"{dotted!r} is not a class")

        cls = PKClass(str(name), parent, self.env)
        cls.origin = self.origin()
        for member in members:
            member_name = member.children[0]
            if str(member_name) in cls.fields or str(member_name) in cls.methods:
                raise self.error(
                    member_name,
                    "ClassError",
                    f"{cls.name!r} already defines {str(member_name)!r}",
                )
            if member.data == "field_decl":
                _, field_type, default = member.children
                cls.fields[str(member_name)] = Field(
                    str(member_name), str(field_type), default, self.env, self.origin()
                )
            else:
                cls.methods[str(member_name)] = self.make_function(member, owner=cls)

        self.env.define(cls.name, "class", cls)

    def call_value(self, callee: PKObject, args: list[PKObject]) -> PKObject:
        if isinstance(callee, Function):
            return self.call_function(callee, args)
        if isinstance(callee, BoundMethod):
            return self.call_function(callee.function, args, receiver=callee.receiver)
        if isinstance(callee, Builtin):
            return callee.call(args)
        if isinstance(callee, PyObject):
            return callee.call(args, self)
        if isinstance(callee, PKClass):
            return self.instantiate(callee, args)
        raise Fault("TypeError", f"{callee.type_label()!r} is not callable")

    def call_method(self, receiver: PKObject, name: str, args: list[PKObject]) -> PKObject:
        return self.call_value(self._attribute(receiver, name), args)

    def call_function(
        self,
        function: Function,
        args: list[PKObject],
        receiver: PKObject | None = None,
    ) -> PKObject:
        if len(args) != len(function.params):
            raise Fault(
                "ArgumentError",
                f"{function.name!r} expects {len(function.params)} argument(s), got {len(args)}",
            )
        if self.call_depth >= MAX_CALL_DEPTH:
            raise Fault("RecursionError", "Maximum call depth exceeded")

        # A call runs in a new scope inside the scope the function was declared
        # in, not inside the scope of whoever called it.
        env = Environment(function.closure)
        for param, arg in zip(function.params, args):
            if not accepts(param.type, arg):
                raise Fault(
                    "ArgumentError",
                    f"Parameter {param.name!r} of {function.name!r} expects "
                    f"{param.type}, got: {arg.type_label()}",
                )
            env.define(param.name, param.type, arg)
        if receiver is not None:
            env.define("self", receiver.type, receiver)
            owner = function.owner
            if owner is not None and owner.parent is not None:
                env.define("super", "super", SuperProxy(receiver, owner.parent))

        # Run as the file the function was written in, so an error inside it is
        # shown against that file's source, not the caller's.
        caller = self.origin()
        if function.origin is not None:
            self._set_origin(function.origin)
        self.call_depth += 1
        try:
            with self.using(env):
                for statement in function.body.children:
                    self.execute(statement)
            result: PKObject = Null()  # fell off the end without returning
        except ReturnSignal as signal:
            result = signal.value
        except (BreakSignal, ContinueSignal) as signal:
            raise self._stray_signal(signal) from None
        finally:
            self.call_depth -= 1
            self._set_origin(caller)

        return self._checked_return(function, result)

    @staticmethod
    def _checked_return(function: Function, result: PKObject) -> PKObject:
        if function.return_type == "void":
            if not isinstance(result, Null):
                raise Fault(
                    "ReturnError", f"{function.name!r} is declared void but returned a value"
                )
            return result
        if isinstance(result, Null):
            raise Fault(
                "ReturnError",
                f"{function.name!r} must return a value of type {function.return_type}",
            )
        if not accepts(function.return_type, result):
            raise Fault(
                "ReturnError",
                f"Return type of {function.name!r} is {function.return_type!r}, "
                f"but received: {result.type_label()}",
            )
        return result

    def instantiate(self, cls: PKClass, args: list[PKObject]) -> Instance:
        instance = Instance(cls)
        for field in cls.all_fields().values():
            if field.default is None:
                instance.attributes[field.name] = Null()
                continue
            caller = self.origin()
            if field.origin is not None:
                self._set_origin(field.origin)
            try:
                with self.using(Environment(field.env)):
                    default = self.evaluate(field.default)
            finally:
                self._set_origin(caller)
            instance.set_attribute(field.name, default)

        init = cls.find_method("init")
        if init is not None:
            self.call_function(init, args, receiver=instance)
        elif args:
            raise Fault(
                "ArgumentError",
                f"{cls.name!r} has no init method, but got {len(args)} argument(s)",
            )
        return instance

    # -------------------------------------------------------------- expressions

    def eval_binary(self, node: Tree) -> PKObject:
        left = self.evaluate(node.children[0])
        right = self.evaluate(node.children[1])
        result = left.binary(node.data, right)
        if result is NotImplemented:
            result = right.reflected_binary(node.data, left)  # e.g. 1 + <python float>
        if result is NotImplemented:
            raise Fault(
                "TypeError",
                f"Unsupported operand types for {BINARY_OPERATORS[node.data]}: "
                f"{left.type_label()!r} and {right.type_label()!r}",
            )
        return result

    def eval_neg(self, node: Tree) -> PKObject:
        operand = self.evaluate(node.children[0])
        result = operand.unary("neg")
        if result is NotImplemented:
            raise Fault("TypeError", f"Cannot negate {operand.type_label()!r}")
        return result

    def eval_true(self, node: Tree) -> PKObject:
        return Bool(True)

    def eval_false(self, node: Tree) -> PKObject:
        return Bool(False)

    def eval_list(self, node: Tree) -> PKObject:
        return List(self.evaluate_args(node.children[0]))

    def eval_index(self, node: Tree) -> PKObject:
        target = self.evaluate(node.children[0])
        return target.get_item(self.evaluate(node.children[1]))

    def eval_attr(self, node: Tree) -> PKObject:
        target_node, name = node.children
        return self._attribute(self.evaluate(target_node), str(name))

    def eval_call(self, node: Tree) -> PKObject:
        name, args_node = node.children
        callee = self._lookup(name)
        return self.call_value(callee, self.evaluate_args(args_node))

    def eval_method_call(self, node: Tree) -> PKObject:
        target_node, name, args_node = node.children
        callee = self._attribute(self.evaluate(target_node), str(name))
        return self.call_value(callee, self.evaluate_args(args_node))

    def evaluate_args(self, args_node: Tree | None) -> list[PKObject]:
        if args_node is None:  # no arguments: ``f()``
            return []
        return [self.evaluate(arg) for arg in args_node.children]

    @staticmethod
    def _attribute(target: PKObject, name: str) -> PKObject:
        value = target.get_attribute(name)
        if value is None:
            raise Fault(
                "AttributeError", f"{target.type_label()!r} has no attribute {name!r}"
            )
        return value


def decode_string(token: Token) -> str:
    """Turn a string literal into its value, processing escapes like ``\\n``."""
    try:
        return ast.literal_eval(str(token))
    except (ValueError, SyntaxError):
        return str(token)[1:-1]


_decode_string = decode_string
