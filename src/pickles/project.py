"""Projects: a folder with a ``pickles.toml``.

    [project]
    name = "hello"             # letters, digits, _ and -
    version = "0.1.0"
    entry = "src/main.pk"      # what `pickles build` / `pickles run` start from

    [build]
    target = "lua"             # what `pickles build` compiles to
    out = "build"              # where it writes (inside the project)

    [dependencies]
    mathlib = { path = "../mathlib" }

A dependency is another project. Its code is the ``src`` folder, and a program
loads it by name:

    use "mathlib";             # mathlib/src/lib.pk (or src/mathlib.pk)
    use "mathlib/vectors";     # mathlib/src/vectors.pk

Which project a file belongs to is found by looking upward from its folder for a
``pickles.toml``, so a dependency's own files see the dependency's dependencies.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .errors import Fault, did_you_mean

MANIFEST = "pickles.toml"
SUFFIX = ".pk"
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
DEFAULT_ENTRY = "src/main.pk"
DEFAULT_TARGET = "lua"
DEFAULT_OUT = "build"


class ProjectError(Exception):
    """A problem with a manifest or a project command; ``hint`` says how to fix it."""

    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint


@dataclass(frozen=True)
class Project:
    root: Path
    name: str
    version: str
    entry: Path | None                 # None for a library (it has no program to run)
    target: str
    out: Path                          # absolute
    dependencies: dict[str, Path] = field(default_factory=dict)  # name -> that project's root

    @property
    def manifest(self) -> Path:
        return self.root / MANIFEST

    @property
    def src(self) -> Path:
        return self.root / "src"

    def sources(self) -> list[Path]:
        return sorted(self.src.rglob(f"*{SUFFIX}")) if self.src.is_dir() else []


# ------------------------------------------------------------------- loading


def find_project(start: Path) -> Project | None:
    """The project that ``start`` (a file or folder) is inside, or None."""
    folder = start.resolve()
    if folder.is_file():
        folder = folder.parent
    for candidate in (folder, *folder.parents):
        if (candidate / MANIFEST).is_file():
            return load_project(candidate)
    return None


def load_project(root: Path) -> Project:
    root = root.resolve()
    return _load(root, (root / MANIFEST).stat().st_mtime_ns)


@lru_cache(maxsize=None)
def _load(root: Path, _modified: int) -> Project:  # `_modified` makes edits show up
    manifest = root / MANIFEST
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise ProjectError(f"{manifest.name} is not valid TOML: {error}", f"Fix it in {manifest}.") from None
    except OSError as error:
        raise ProjectError(f"Cannot read {manifest}: {error.strerror}") from None

    section = _table(data, "project", manifest)
    name = section.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ProjectError(
            f"{manifest.name}: [project] needs a name made of letters, digits, _ and -"
            + (f" (got {name!r})" if name is not None else ""),
            'For example:  name = "my-program"',
        )
    version = section.get("version", "0.1.0")
    if not isinstance(version, str):
        raise ProjectError(f"{manifest.name}: version must be a string, like \"0.1.0\"")

    entry_text = section.get("entry")
    if entry_text is None and (root / DEFAULT_ENTRY).is_file():
        entry_text = DEFAULT_ENTRY
    entry = None
    if entry_text is not None:
        entry = _inside(root, entry_text, "entry", manifest)
        if not entry.is_file():
            raise ProjectError(
                f"{manifest.name}: the entry file {entry_text!r} does not exist",
                f"Create it, or point `entry` at your program in [project].",
            )

    build = _table(data, "build", manifest)
    target = build.get("target", DEFAULT_TARGET)
    out_text = build.get("out", DEFAULT_OUT)
    if not isinstance(target, str) or not isinstance(out_text, str):
        raise ProjectError(f"{manifest.name}: [build] target and out must be strings")
    out = _inside(root, out_text, "out", manifest)
    if out == root:
        raise ProjectError(f"{manifest.name}: `out` cannot be the project folder itself", 'Use a subfolder, e.g.  out = "build"')

    dependencies: dict[str, Path] = {}
    for dep, value in _table(data, "dependencies", manifest).items():
        dependencies[dep] = _dependency(root, dep, value, manifest)

    return Project(root, name, version, entry, target, out, dependencies)


def _table(data: dict, key: str, manifest: Path) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ProjectError(f"{manifest.name}: [{key}] must be a table")
    return value


def _inside(root: Path, text, what: str, manifest: Path) -> Path:
    if not isinstance(text, str) or not text:
        raise ProjectError(f"{manifest.name}: `{what}` must be a path inside the project")
    path = (root / text).resolve()
    if not path.is_relative_to(root):
        raise ProjectError(f"{manifest.name}: `{what}` ({text}) points outside the project")
    return path


def _dependency(root: Path, name: str, value, manifest: Path) -> Path:
    from .modules import stdlib_modules

    if not name.isidentifier():
        raise ProjectError(
            f"{manifest.name}: {name!r} is not a usable dependency name",
            "A dependency is loaded as  use \"name\";  so its name has to be a plain identifier.",
        )
    if name in {m.split("/")[0] for m in stdlib_modules()}:
        raise ProjectError(
            f"{manifest.name}: dependency {name!r} has the name of a standard module",
            "Standard modules are found first, so a dependency with that name could never be loaded. Rename it.",
        )
    path = value.get("path") if isinstance(value, dict) else value
    if not isinstance(path, str):
        raise ProjectError(
            f"{manifest.name}: dependency {name!r} needs a path",
            f'For example:  {name} = {{ path = "../{name}" }}',
        )
    folder = (root / path).resolve()
    if not (folder / MANIFEST).is_file():
        raise ProjectError(
            f"{manifest.name}: dependency {name!r}: there is no project at {path}",
            f"A dependency is a folder with a {MANIFEST} (create one with `pickles new --lib`).",
        )
    return folder


# ---------------------------------------------------------------- resolution


def resolve_package(spec: str, directory: Path) -> Path | None:
    """The file for ``use "<spec>";`` when ``spec`` names a dependency of the project
    that ``directory`` is in; None when it does not (the caller reports that).

    Raises a ``Fault`` when the dependency is named but the module is not in it.
    """
    try:
        project = find_project(directory)
    except ProjectError as error:
        raise Fault("ImportError", error.message, error.hint) from None
    if project is None:
        return None
    first, _, rest = spec.removesuffix(SUFFIX).partition("/")
    if first not in project.dependencies:
        return None

    src = project.dependencies[first] / "src"
    candidates = [rest] if rest else ["lib", first]
    for candidate in candidates:
        path = (src / f"{candidate}{SUFFIX}").resolve()
        private = any(part.startswith("_") for part in Path(candidate).parts)
        if path.is_relative_to(src) and path.is_file() and not private:
            return path
    available = sorted(p.relative_to(src).with_suffix("").as_posix() for p in src.rglob(f"*{SUFFIX}")) if src.is_dir() else []
    available = [m for m in available if not any(part.startswith("_") for part in m.split("/"))]
    shown = ", ".join(f"{first}/{m}" if m not in ("lib", first) else first for m in available)
    suggestion = did_you_mean(rest, [m for m in available if m not in ("lib", first)], '"') if rest else None
    raise Fault(
        "ImportError",
        f"The dependency {first!r} has no module {spec!r}" if rest else f"The dependency {first!r} has no lib.pk to load",
        (suggestion.replace('"', f'"{first}/', 1) + "\n" if suggestion else "")
        + (f"Modules in {first}: {shown}." if shown else f"{first} has no .pk files in its src folder."),
    )


def dependency_names(directory: Path) -> list[str]:
    try:
        project = find_project(directory)
    except ProjectError:
        return []
    return sorted(project.dependencies) if project else []


# ------------------------------------------------------------- manifest edits


def manifest_text(name: str, library: bool = False, target: str = DEFAULT_TARGET) -> str:
    entry = "" if library else f'entry = "{DEFAULT_ENTRY}"\n'
    return (
        f'[project]\nname = "{name}"\nversion = "0.1.0"\n{entry}\n'
        f'[build]\ntarget = "{target}"\nout = "{DEFAULT_OUT}"\n\n'
        "[dependencies]\n"
        '# name = { path = "../name" }\n'
    )


def edit_dependency(manifest: Path, name: str, path: str | None) -> None:
    """Add (or change) the dependency ``name``, or remove it when ``path`` is None."""
    lines = manifest.read_text(encoding="utf-8").splitlines()
    header = next((i for i, l in enumerate(lines) if l.strip() == "[dependencies]"), None)
    if header is None:
        lines += ["", "[dependencies]"]
        header = len(lines) - 1
    end = next((i for i in range(header + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    existing = next(
        (i for i in range(header + 1, end) if re.match(rf"\s*{re.escape(name)}\s*=", lines[i])), None
    )
    if path is None:
        if existing is None:
            raise ProjectError(f"{name!r} is not a dependency of this project")
        del lines[existing]
    else:
        line = f"{name} = {{ path = {json.dumps(path)} }}"
        if existing is not None:
            lines[existing] = line
        else:
            insert = end
            while insert > header + 1 and not lines[insert - 1].strip():
                insert -= 1
            lines.insert(insert, line)
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
