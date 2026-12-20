from collections import deque, defaultdict

from lark import Tree, Token
from lark.visitors import Interpreter
from .errors import send_error
from .runtime import *

class Variable:
    def __init__(
        self,
        name,
        type,
        value
    ):
        self.name, self.type, self.value = name, type, value

class Program(Interpreter):
    def __init__(self):
        self.checker = TypeChecker()
        
        self.scopes = deque()
        self.pkcall_stack = deque()
        
        self.enter_scope() # global scope

        self.source = ""

        self.generate_operations()

        # builtin functions

        self.scope["print"]=Variable(
            "print", "PKObject", print
        )
    
    def generate_operations(self):
        for op in [
            "add", "sub", "div", "mul", "eq", "neq", "gt", "ge", "lt", "le"
        ]:
            
            def closure(tree, op=op):
                left, *values = map(
                    self._eval,
                    tree.children
                )
                for right in values:
                    if self.checker.is_same_type(
                        left, right
                    ):
                        left = left.methods_get(f"__{op}__")(right)
                return left
                        
            setattr(self, op, closure)

    def enter_scope(self):
        self.scope=dict()
        self.scopes.append(self.scope)
    def leave_scope(self):
        res = self.scopes.pop()
        self.scope=self.scopes[-1]
        return res

    def get_variable(
        self,
        name,

        obj: Token | Tree
    ):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        send_error(
            self,
            obj,
            "ReferenceError",
            f"Variable: {name!r} has not been initialized yet"
        )

    def create_variable(
        self,
        name,
        given_type,
        value,

        obj: Token | Tree
    ):
        if self.checker.validate_type(
            given_type, value
        ):
            self.scope[name]=Variable(
                name,
                given_type,
                value
            )
            return
        send_error(
            self,
            obj,
            "MismatchedTypes",
            f"Unable to assign"
        )

    def return_stmt(self, tree):
        if len(self.pkcall_stack)==0:
            send_error(
                self,
                tree,
                "ReturnError",
                "Returned outside of function"
            )
        current_function = self.pkcall_stack.pop()
        return_value = self._eval(tree.children[0])

        current_function.return_value = return_value
        

    def _eval(self, node):
        if isinstance(node, Tree):
            return self.visit(node)
        if isinstance(node, Token):
            match node.type:
                case "NUMBER":
                    return Number("i32", node.value)
                case "CNAME":
                    return self.get_variable(node.value, node).value
                case "INT_TYPE":
                    return node.value
                case "ESCAPED_STRING":
                    return node.value[1:-1]
                case _:
                    raise Exception("Wtf is this: "+str(node.type))
        return node

    def assign_implied(self, tree):
        var_name, v = tree.children
        value = self._eval(v)
        
        self.create_variable(
            var_name,
            value.type,
            value,
            tree
        )

    def if_stmt(self, tree):
        condition, scope, *other_branches = tree.children

        if bool(self._eval(condition)):
            self.enter_scope()
            self.visit(scope)
            self.leave_scope()
        else:
            for branch in other_branches:
                if branch.data == "else_stmt":
                    self.enter_scope()
                    self.visit(branch.children[0])
                    self.leave_scope()
                    break
                condition, scope = branch.children
                if bool(self._eval(condition)):
                    self.enter_scope()
                    self.visit(scope)
                    self.leave_scope()
                    break
        
    def assign(self, tree):
        var_name = tree.children[0]
        type, value = map(
            self._eval,
            tree.children[1:]
        )

        self.create_variable(
            var_name,
            type,
            value,
            tree
        )

    def get_params(self, tree):
        if tree.data=="param":
            return [self.visit(tree)]

        return map(self._eval, tree.children)
    
    def param(self, node):
        name, type = node.children
        return Parameter(
            name, type
        )
    def fn_decl(self, tree):
        name, _params, return_type, block = tree.children
        parameters = self.get_params(_params)

        self.create_variable(
            name.value,
            return_type.value,
            Function(
                name.value,
                parameters,
                return_type.value,
                block
            ),
            tree
        )
    def call(self, tree):
        method, *arguments = map(
            self._eval,
            tree.children
        )
        if isinstance(method, Function):
            self.enter_scope()
            for _arg, p in zip(arguments, method.params):
                arg = self._eval(_arg)
                if self.checker.is_same_type(
                    arg, p
                ):
                    self.create_variable(
                        p.name,
                        p.type,
                        arg,
                        tree
                    )
                else:
                    send_error(
                        self,
                        tree,
                        "ArgumentError",
                        f"Parameter {p.name!r} of {method.name!r} expects {p.type}, got: {arg_type!r}"
                    )
            self.pkcall_stack.append(method)
            self.visit(method.scope)
            self.leave_scope()
            
            rv = method.return_value
            if self.checker.validate_type(
                rv.type, method
            ):
                return rv
            else:
                send_error(
                    self,
                    tree,
                    "ReturnError",
                    f"Return type of {method.name!r} is {method.type!r}, but recieved: {rv.type}"
                )

        return method(*arguments)
