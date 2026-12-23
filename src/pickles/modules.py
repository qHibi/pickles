"""Finding the file behind ``use "name";``.

Two kinds of name are understood:

    use "sys";            a standard module, from ``src/stdlib``
    use "mathlib";        a dependency of the project (see project.py)
    use "./helpers";      a file, relative to the file that says ``use``
    use "../lib/util";    the same, one folder up
    use "/abs/path/x";    an absolute path

A ``.pk`` ending is optional. A module is bound to the last part of its name
(``util`` above), or to the name given with ``as``.
"""

from __future__ import annotations

from pathlib import Path

from .errors import Fault, did_you_mean
from .project import dependency_names, resolve_package

SUFFIX = ".pk"
STDLIB_DIR = Path(__file__).resolve().parent.parent / "stdlib"


def stdlib_modules() -> list[str]:
    """The names of the standard modules, as ``use`` spells them."""
    names = []
    for path in sorted(STDLIB_DIR.rglob(f"*{SUFFIX}")):
        relative = path.relative_to(STDLIB_DIR).with_suffix("")
        if not any(part.startswith("_") for part in relative.parts):
            names.append(relative.as_posix())
    return names


def display_path(path: Path) -> str:
    """How a file is named in error messages: relative to here when it can be."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def binding_name(spec: str) -> str:
    """The name a module is bound to by default: the last part of its path."""
    return Path(spec.removesuffix(SUFFIX)).name


def resolve_module(spec: str, directory: Path) -> Path:
    """Find the file for ``use "<spec>";`` written in a file inside ``directory``."""
    if not spec.strip():
        raise Fault(
            "ImportError",
            "The module name is empty",
            'Say which module to load:  use "sys";  or  use "./file";',
        )

    name = spec.removesuffix(SUFFIX)
    if spec.startswith(("./", "../")) or Path(spec).is_absolute():
        path = (directory / f"{name}{SUFFIX}").resolve()
        if path.is_file():
            return path
        raise Fault(
            "ImportError", f"Cannot find the module {spec!r}", _missing_file_hint(spec, path)
        )

    path = (STDLIB_DIR / f"{name}{SUFFIX}").resolve()
    in_stdlib = path.is_relative_to(STDLIB_DIR) and not any(
        part.startswith("_") for part in path.relative_to(STDLIB_DIR).parts
    )
    if in_stdlib and path.is_file():
        return path
    package = resolve_package(spec, directory)  # a dependency of the project
    if package is not None:
        return package
    what = "standard module or dependency" if dependency_names(directory) else "standard module"
    raise Fault(
        "ImportError",
        f"There is no {what} named {spec!r}",
        _missing_stdlib_hint(name, directory),
    )


def _missing_stdlib_hint(name: str, directory: Path) -> str:
    if (directory / f"{name}{SUFFIX}").is_file():
        return (
            f'There is a file called {name}{SUFFIX} next to this one. '
            f'Files are loaded with a "./" in front:  use "./{name}";'
        )
    available = stdlib_modules()
    dependencies = dependency_names(directory)
    suggestion = did_you_mean(name.split("/")[0], [*available, *dependencies], '"')
    listing = f"The standard modules are: {', '.join(available)}." if available else "There are no standard modules."
    if dependencies:
        listing += f"\nThis project's dependencies are: {', '.join(dependencies)}."
    return f"{suggestion}\n{listing}" if suggestion else listing


def _missing_file_hint(spec: str, path: Path) -> str:
    folder = path.parent
    if not folder.is_dir():
        return f"The folder {display_path(folder)} does not exist."
    siblings = sorted(p.stem for p in folder.glob(f"*{SUFFIX}"))
    if not siblings:
        return f"There are no {SUFFIX} files in {display_path(folder)}."
    prefix = spec[: spec.rfind("/") + 1]
    suggestion = did_you_mean(path.stem, siblings, '"')
    if suggestion:
        # `Did you mean "util"?` -> keep the folder part the programmer wrote.
        return suggestion.replace('"', f'"{prefix}', 1)
    return f"Files in {display_path(folder)}: {', '.join(siblings[:8])}."
