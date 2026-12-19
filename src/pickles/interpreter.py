from collections import deque, defaultdict

from lark import Tree, Token
from lark.visitors import Interpreter
from .errors import send_error

INT_SPECS: dict[str, tuple[int, bool]] = {
    "i8":  (8, True),
    "u8":  (8, False),
    "i16": (16, True),
    "u16": (16, False),
    "i32": (32, True),
    "u32": (32, False),
    "i64": (64, True),
    "u64": (64, False),
}

def wrap_int(value: int, bits: int, signed: bool) -> int:
    modulus = 1 << bits          # 256 for 8-bit, 65536 for 16-bit, etc.
    wrapped = value & (modulus - 1)  # identical to value % modulus in Python
    if signed and wrapped >= (modulus >> 1):
        wrapped -= modulus
    return wrapped

def transform(target_type: str, num: int)->int:
    bits, signed = INT_SPECS[target_type]
    converted = wrap_int(int(num), bits, signed)

    return converted


class TypeChecker:
    def __init__(self):
        pass

    def is_same_type(
        self,
        target: PKObject,
        object: PKObject
    ):
        return self.get_type(target.type) == self.get_type(target.type)
    def validate_type(
        self,
        type: str,
        value: PKObject
    ):
        return self.get_type(type) == self.get_type(value.type)

    def get_type(self, type):
        if type in INT_SPECS:
            return "Number"
        return type

def private(fn):
    fn._pk_private = True
    return fn

class PKObject:
    _declared_methods: dict[str, object] = {}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        methods = dict()
        for name, attr in cls.__dict__.items():
            if getattr(attr, "_pk_private", False):
                methods[name] = attr
        cls._declared_methods = methods

    def __init__(
        self, _type, value
    ):
        self.type = _type
        self.value = value
        self.name = "object"

        self.class_methods = {
            name: fn.__get__(self, type(self))
            for name, fn in self._declared_methods.items()
        }
        self.attributes = {}
    def methods_get(
        self, name,
    ):
        return self.class_methods[name]

    def get_attribute(
        self, name,
        obj: Token | Tree
    ):
        if name not in self.attributes:
            send_error(
                self,
                obj,
                "AttributeError",
                f"{name} is not an attribute of type {self.name}"
            )
            return # send_error is already fatal and exits the program but this is to make sure
        return self.attributes[name]

class Null(PKObject):
    def __init__(self):
        super().__init__(
            "None", None
        )
    def __repr__(self)->str:
        return "undefined"

class Number(PKObject):
    def __init__(self, true_type, value):
        super().__init__(
            "Number", transform(
                true_type, value
            )
        )
        self.true_type = true_type
        self.name = "number"

    def __repr__(self):
        return str(self.value)

    def __bool__(self):
        return self.value!=0

    @private
    def __add__(self, right):
        return Number(
            self.true_type,
            self.value+right.value
        )
    @private
    def __mul__(self, right):
        return Number(
            self.true_type,
            self.value*right.value
        )
    @private
    def __div__(self, right):
        return Number(
            self.true_type,
            self.value/right.value
        )
    @private
    def __sub__(self, right):
        return Number(
            self.true_type,
            self.value-right.value
        )
    @private
    def __eq__(self, right):
        return self.value==right.value
    @private
    def __neq__(self, right):
        return self.value!=right.value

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
        self.enter_scope() # global scope

        self.source = ""

        self.generate_operations()

        # builtin functions

        self.scope["print"]=Variable(
            "print", "PKObject", print
        )
    
    def generate_operations(self):
        for op in [
            "add", "sub", "div", "mul", "eq", "neq"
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
                    return node.value
                case _:
                    raise Exception("Wtf is this: "+str(node.type))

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

        if self._eval(condition):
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
                if self._eval(condition):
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
    def call(self, tree):
        method, *arguments = map(
            self._eval,
            tree.children
        )

        method(*arguments)
