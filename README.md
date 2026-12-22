# Pickles

A small statically-typed scripting language, written in Python with
[Lark](https://github.com/lark-parser/lark).

```
uv run main                 # start the REPL
uv run main program.pk      # run a file
uv run test                 # run every src/tests/**/*.pk and compare with its .expected
uv run compile program.pk -target lua -o program.lua    # translate to another language
uv run compile -targets                                 # list the targets
```

## The language

```
// variables: declare with a type, or let the type be inferred
x: i32 = 9;
y = x * 2;        // declares y the first time...
y = y + 1;        // ...and updates it afterwards (the type can't change)

// types: i8 u8 i16 u16 i32 u32 i64 u64, str, bool, list, void, and class names
name = "pickles";
ok = 1 < 2;               // true / false
xs = [1, 2, 3];

// functions
add(a: i32, b: i32): i32 {
	return a + b;
}

// branching
if x > 5 {
	print("big");
} else if x > 0 {
	print("small");
} else {
	print("not positive");
}
```

Operators, loosest to tightest: `== != < <= > >=`, `+ -`, `* / %`, unary `-`.
Division and `%` round toward zero.

### Loops

```
while i < 10 { i = i + 1; }

for i = 0; i < 10; i = i + 1 { print(i); }     // C-style
for i: i32 = 0; i < 10; i = i + 1 { ... }      // with a declared loop variable

for item in [10, 20, 30] { print(item); }       // iteration
for i in range(10) { }                          // range(stop)
for i in range(2, 10) { }                       // range(start, stop)
for i in range(10, 0, -2) { }                   // range(start, stop, step)
for ch in "abc" { }                             // strings give their characters
```

`break` leaves the innermost loop and `continue` skips to its next iteration.
Variables declared in a loop belong to the loop.

Anything with `has_next()` and `next()` methods can be iterated too, and so can
anything with an `iter()` method that returns something iterable (see classes).

### Classes

```
class Animal {
	name: str = "";                       // fields are declared, with an optional default
	sound: str = "...";

	init(name: str): void {               // init is the constructor
		self.name = name;
	}

	speak(): str {
		return self.name + " says " + self.sound;
	}
}

class Dog extends Animal {                // single inheritance
	init(name: str): void {
		super.init(name);                 // run the parent's version
		self.sound = "Woof";
	}

	speak(): str {                        // overrides Animal.speak
		return super.speak() + "!";
	}
}

d = Dog("Rex");
print(d.speak());                         // Rex says Woof!
pet: Animal = d;                          // a subclass instance fits its parent's type
```

- Methods look fields and other methods up through `self`; there is no implicit `self`.
- A subclass inherits fields, methods and `init`, and may redeclare a field to change its default.
- Assigning to a field that no class in the chain declares is an error.

### Built-in functions

`print(...)`, `str(x)`, `len(x)`, `range(...)`, `push(list, x)`, `pop(list)`,
and `__import__("name")` (see Python modules below).

### Modules

```
use "sys";                      // a standard module (src/stdlib/sys.pk)
use "./helpers";                // a file next to this one
use "../lib/shapes" as shapes;  // choose the name you get it under

print(helpers.double(21));
class Square extends shapes.Shape { }    // classes can come from modules
```

- A path starting with `./`, `../` or `/` is relative to the file that says `use`;
  a bare name is looked up in the standard library only.
- A file runs once, the first time it is used. Using it again gives the same module.
- A module has a scope of its own: it cannot see (or clobber) the importer's names.
- Names starting with `_` are private to their module.
- Two modules that use each other are an error (a circular import).
- An error inside a module is reported against that module's file.

### Python modules

`__import__` loads any Python module. Python values become pickles values and
back: `None`, bools, ints (i32/i64/u64), strings, lists, tuples (as lists) and
ranges convert; anything else (dicts, `Fraction`, ...) stays an opaque handle
that keeps its methods, attributes, indexing, iteration and operators. pickles
functions can be passed to Python as callbacks.

```
math = __import__("math");
print(math.gcd(12, 18));                  // 6
fractions = __import__("fractions");
print(fractions.Fraction(1, 2) + fractions.Fraction(1, 3));   // 5/6
print(__import__("functools").reduce(add, [1, 2, 3]));        // add is a pickles function
```

Names starting with `_` are not reachable, a Python exception becomes a
`PythonError`, and a Python integer that does not fit in 64 bits is a
`ConversionError`. This gives a program the full power of Python, so only run
programs you trust.

### Errors

Syntax and lexer errors say what is wrong and how to fix it:

```
[SyntaxError]: Unknown keyword 'elif'
 | Line: 2, Column: 1
  elif y { }
  ^^^^
 = hint: Chain conditions with `else if`:
           if a { ... } else if b { ... } else { ... }
```

## Compiling

`uv run compile file.pk -target lua -o file.lua` writes a self-contained Lua 5.3+
program (the small runtime it needs is embedded). Without `-o` it prints to stdout.

The Lua target does not support `use` or `__import__` (they report a
`CompileError`), and it does not check types at run time. Every number is a
wrapped i32, `/` and `%` round toward zero, and the output matches the
interpreter on the test programs (`uv run test` also runs them through Lua when
`lupa` is installed or a `lua` program is on the PATH).

Targets live in `src/pickles/compilers/`. To add one, add a module there that
subclasses `Compiler` and is decorated with `@register` (see `base.py`); it is
discovered automatically.

## Source layout

```
src/pickles/
  grammar.lark      the grammar
  syntax.py         parsing, and the hints for syntax / lexer errors
  cli.py            running files, the REPL, the test runner, the compile command
  interpreter.py    Program: evaluates statements and expressions
  modules.py        finding the file a `use` refers to
  interop.py        the Python bridge behind __import__
  highlighter.py    syntax colouring (errors, REPL)
  compilers/        compiler targets (lua.py, plus base.py to write more)
  values.py         numbers, strings, bools, lists, ranges
  objects.py        functions, classes, instances, super
  environment.py    variables and scopes
  typecheck.py      which values fit which declared types
  prelude.py        built-in functions
  signals.py        return / break / continue
  errors.py         error types and how they are printed
src/tests/          *.pk programs, each with the output it must produce (*.expected)
```

To add a test, put a `name.pk` in `src/tests/` and the exact output it should
print in `name.expected` (for a program that is meant to fail, that includes the
error message; see `src/tests/errors/`).
