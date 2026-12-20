from dataclasses import dataclass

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
        return self.get_type(target.type) == self.get_type(object.type)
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

    def set_attribute(
        self, name,
        value,
        obj: Token | Tree
    ):
        self.attributes[name] = value

class Null(PKObject):
    def __init__(self):
        super().__init__(
            "None", None
        )
    def __repr__(self)->str:
        return "undefined"

class Function(PKObject):
    def __init__(
        self,
        name,
        params,
        type,
        block
    ):
        self.name = name
        self.params = params
        self.type = type
        self.scope = block

        self.return_value = None

@dataclass
class Parameter:
    name: str
    type: str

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
    def __lt__(self, right): return self.value<right.value

    @private
    def __le__(self, right): return self.value<=right.value
    
    @private
    def __gt__(self, right): return self.value>right.value
    
    @private
    def __ge__(self, right): return self.value>=right.value
    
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
