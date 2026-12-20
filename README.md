# Pickles

A small statically-typed scripting language, written in Python with
[Lark](https://github.com/lark-parser/lark).

```
uv run main                 # start the REPL
uv run main program.pk      # run a file
uv run test                 # run every src/tests/**/*.pk and compare with its .expected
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

`print(...)`, `str(x)`, `len(x)`, `range(...)`, `push(list, x)`, `pop(list)`.

## Source layout

```
src/pickles/
  grammar.lark      the grammar
  cli.py            parser setup, running files, the REPL, the test runner
  interpreter.py    Program: evaluates statements and expressions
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
