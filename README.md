# Pickles

A small statically-typed scripting language, written in Python with
[Lark](https://github.com/lark-parser/lark).

```
uv run pickles                          # start the REPL
uv run pickles program.pk               # run a file (short for `pickles run program.pk`)
uv run pickles test                     # run every src/tests/**/*.pk and compare with its .expected
uv run pickles compile program.pk -o program.lua    # translate to another language
uv run pickles --help                   # everything else
```

## Command line

One command, a few subcommands; every one has `--help`.

| Command | What it does |
|---|---|
| `pickles [run] [file] [args...]` | Run a program (with no file: the project's program inside a project, otherwise the REPL). Everything after `file` is passed to the program as `sys.argv`. Options: `-b/--benchmark`, `--show-ast`. |
| `pickles compile file -t lua -o out.lua` | Translate a program. `-t/--target` defaults to `lua`; `--list-targets` lists them. Without `-o` the result is printed. |
| `pickles test [name ...]` | Run the tests whose path contains a name (all if none). `--overwrite` rewrites the `.expected` files; `--targets lua,go` (or `none`) picks which compiled targets are compared with the interpreter. |
| `pickles highlight file` | Print a file with syntax colouring. |
| `pickles new name [--lib]` / `pickles init` | Create a project in a new folder / the current one. |
| `pickles build [-t target]` | Compile the project for its target (see Projects). |
| `pickles check` | Parse every file under `src/` and compile the program, reporting every problem. |
| `pickles clean` | Delete the build folder. |
| `pickles add path [-n name]` / `pickles remove name` | Add or remove a dependency. |
| `pickles info` | Show the current project. |

Mistakes on the command line are reported like the language's own errors
(`[ArgumentError]: ...` with a hint). Help is coloured on a terminal; set
`NO_COLOR` to turn that off.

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

### Preprocessor

Code can differ per target with `#(if ...){ ... }` blocks, resolved before the
program is parsed. `COMPILE_TARGET` is `"interpreter"` when a program runs and
the target's name (`"lua"`) when it is compiled:

```
#(if COMPILE_TARGET == "interpreter") {
	sys = __import__("sys");          // Python only
}
#(else if COMPILE_TARGET == "lua") {
	exit(code: i32): void { __lua("os.exit(code)"); }
}
#(else) {
	// every other target
}
```

Conditions use names, `"strings"`, `==`, `!=`, `&&`, `||`, `!` and parentheses, and
blocks nest. Blocks that are not taken are blanked out, so line numbers in error
messages stay right. In a block for the Lua target, `__lua("expression")` pastes
Lua into the output. The standard library uses all of this: see `src/stdlib/sys.pk`.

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

## Projects

A project is a folder with a `pickles.toml`. `pickles new hello` makes one:

```
hello/
  pickles.toml        name, entry point, default target, dependencies
  src/main.pk
  .gitignore
```

```toml
[project]
name = "hello"
version = "0.1.0"
entry = "src/main.pk"        # what `pickles run` and `pickles build` start from

[build]
target = "lua"               # lua or go; `pickles build -t go` overrides it
out = "build"                # build/<target>/ holds the output

[dependencies]
mathlib = { path = "../mathlib" }
```

- `pickles run` (no file) runs the entry; `pickles build` compiles it to `build/<target>/`,
  including every module it uses. For Go it also builds a binary, `build/hello`
  (`--source-only` skips that; without Go installed only the sources are written).
- A **dependency** is another project, usually a library (`pickles new --lib mathlib`).
  Its code is its `src/` folder, and programs load it by name, after the standard library:
  `use "mathlib";` loads `mathlib/src/lib.pk`, `use "mathlib/vectors";` loads
  `mathlib/src/vectors.pk`. Files starting with `_` stay private to their package.
- Which project a file belongs to is found by looking upward for `pickles.toml`, so this also
  works for a single file inside a project (`pickles run src/main.pk`), and a dependency's own
  dependencies stay its own.
- `pickles add ../mathlib` edits `[dependencies]` for you.

## Compiling

`uv run pickles compile file.pk -t lua -o file.lua` writes a self-contained Lua 5.3+
program (the small runtime it needs is embedded). Without `-o` it prints to stdout.

`use "./x"` becomes `require("x")`: every module a program uses is compiled to a
file of its own, written next to the output together with a shared
`pickles_runtime.lua` (so `-o` is needed; a program without `use` is one
self-contained file). Modules keep their behaviour: a name is read from the
module when you use it, so changes made by the module's own functions are seen.

`__import__` loads Python modules, so it is a `CompileError` for Lua. It does
not have to be: see the preprocessor. The target also does not check types at
run time. Every number is a
wrapped i32, `/` and `%` round toward zero, and the output matches the
interpreter on the test programs (`pickles test` also runs them through Lua with `lupa`).

### The Go target

`pickles compile file.pk -t go -o build/main.go` writes a small Go module (Go 1.23+):
`main.go`, one `mod_N_name.go` per `use`, `go.mod`, and `pk/pk.go`, the runtime.
Run it with `go run .` in that folder. Values are dynamic like in the interpreter
(everything is an `any`; numbers are `int32`, so overflow wraps the same way), and
a compiled program is far faster than the interpreter. Library code written for
several targets uses the preprocessor, with `__go("expression")` pasting Go into
the output (like `__lua` for Lua). `__import__` is not available, as with Lua.

Targets live in `src/pickles/compilers/`. To add one, add a module there that
subclasses `Compiler` and is decorated with `@register` (see `base.py`); it is
discovered automatically.

## Source layout

```
src/pickles/
  grammar.lark      the grammar
  syntax.py         parsing, and the hints for syntax / lexer errors
  cli/              the `pickles` command: app.py (argparse), commands.py, testing.py, formatter.py
  preprocess.py     #(if ...) blocks
  project.py        pickles.toml, dependencies, finding a file's project
  interpreter.py    Program: evaluates statements and expressions
  modules.py        finding the file a `use` refers to
  interop.py        the Python bridge behind __import__
  highlighter.py    syntax colouring (errors, REPL)
  compilers/        compiler targets (lua.py, go.py, plus base.py to write more)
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
