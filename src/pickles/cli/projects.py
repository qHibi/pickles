"""Project commands: new, init, build, check, clean, add, remove, info.

A project is a folder with a ``pickles.toml`` (see project.py). Commands that
act on the current project look for the manifest in the current folder and the
folders above it, like git does.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..compilers import available, compile_bundle
from ..errors import PKError
from ..modules import display_path
from ..project import (
    DEFAULT_ENTRY,
    MANIFEST,
    NAME_RE,
    Project,
    ProjectError,
    edit_dependency,
    find_project,
    load_project,
    manifest_text,
)
from ..syntax import parse
from .commands import RECURSION_LIMIT, fail

HELLO = '''// Run it:      pickles run
// Compile it:  pickles build
print("Hello from {name}!");
'''
LIBRARY = '''// A library's code is its src/ folder: programs load this file with  use "{name}";
greet(name: str): str {{ return "Hello, " + name + "!"; }}
'''
GITIGNORE = "build/\n"


def report(error: ProjectError) -> None:
    text = f"[ProjectError]: {error.message}"
    if error.hint:
        text += "\n = hint: " + error.hint.replace("\n", "\n         ")
    fail(text)


def current_project(args=None) -> Project:
    """The project the current folder belongs to; stops the command when there is none."""
    try:
        project = find_project(Path.cwd())
    except ProjectError as error:
        report(error)
    if project is None:
        fail(
            f"[ProjectError]: there is no {MANIFEST} in this folder or above it\n"
            " = hint: create a project with  pickles new NAME  (or  pickles init  in an existing folder)"
        )
    return project


def validate_target(name: str) -> None:
    if name not in available():
        fail(f"[ProjectError]: unknown compile target {name!r}\n = hint: targets are: {', '.join(available())}")


# --------------------------------------------------------------- new / init


def scaffold(root: Path, name: str, library: bool, target: str) -> list[Path]:
    """Create the project files that are missing; return what was written."""
    written = []

    def write(path: Path, text: str) -> None:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            written.append(path)

    write(root / MANIFEST, manifest_text(name, library, target))
    if library:
        write(root / "src" / "lib.pk", LIBRARY.format(name=name))
    else:
        write(root / DEFAULT_ENTRY, HELLO.format(name=name))
    write(root / ".gitignore", GITIGNORE)
    return written


def check_name(name: str) -> None:
    if not NAME_RE.fullmatch(name):
        fail(
            f"[ProjectError]: {name!r} is not a usable project name\n"
            " = hint: use letters, digits, _ and -, starting with a letter or _"
        )


def new_command(args) -> None:
    root = Path(args.name)
    name = root.resolve().name
    check_name(name)
    validate_target(args.target)
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        fail(f"[ProjectError]: {root} already exists and is not empty\n = hint: use  pickles init  inside it instead")
    for path in scaffold(root, name, args.lib, args.target):
        print(f"created {path}")
    if args.lib:
        print(f"\nNext:  use it from another project with  pickles add {root}")
    else:
        print(f"\nNext:  cd {root}  &&  pickles run")


def init_command(args) -> None:
    root = Path.cwd()
    if (root / MANIFEST).exists():
        fail(f"[ProjectError]: {MANIFEST} already exists here")
    name = args.name or root.name
    check_name(name)
    validate_target(args.target)
    for path in scaffold(root, name, args.lib, args.target):
        print(f"created {display_path(path)}")


# ------------------------------------------------------------------- build


def build_project(project: Project, target: str, binary: bool = True, quiet: bool = False) -> Path:
    """Compile the project's entry for ``target``; returns the folder written."""
    if project.entry is None:
        raise ProjectError(
            f"{project.name} is a library: it has no program to build",
            "Set `entry` in [project] to build it, or use it from another project's dependencies.",
        )
    compiler = available()[target]
    out = project.out / target
    if out.exists():  # start clean so files of deleted modules do not linger
        shutil.rmtree(out)
    shown = display_path(project.entry)
    bundle = compile_bundle(
        project.entry.read_text(encoding="utf-8"), target, shown,
        directory=project.entry.parent, program_name=project.name,
    )
    main = compiler.main_name or f"{project.name}{compiler.extension}"
    written = {out / main: bundle.main, **{out / name: text for name, text in bundle.files.items()}}
    for path, text in written.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if not quiet:
        print(f"compiled {project.name} for {target}: {len(written)} file(s) in {display_path(out)}")
    if target == "go" and binary:
        build_go_binary(project, out, quiet)
    return out


def build_go_binary(project: Project, out: Path, quiet: bool) -> None:
    go = shutil.which("go")
    if go is None:
        if not quiet:
            print(f"Go is not installed, so no binary was built. Run it with:  cd {display_path(out)} && go run .")
        return
    binary = project.out / project.name
    done = subprocess.run(
        [go, "build", "-o", str(binary), "."], cwd=out, capture_output=True, text=True,
        env={**os.environ, "GOFLAGS": "-mod=mod", "GOTOOLCHAIN": "local"},
    )
    if done.returncode != 0:
        fail(f"[BuildError]: the Go compiler rejected the generated code\n{done.stderr.strip()}")
    if not quiet:
        print(f"built {display_path(binary)}")


def build_command(args) -> None:
    sys.setrecursionlimit(RECURSION_LIMIT)
    project = current_project()
    target = args.target or project.target
    validate_target(target)
    try:
        build_project(project, target, binary=not args.source_only)
    except ProjectError as error:
        report(error)
    except PKError as error:
        fail(error.format())


# ------------------------------------------------------------ check / clean


def check_command(args) -> None:
    """Parse every file under src/ (for the interpreter and the build target), and
    compile the entry for the build target; report every problem, not just the first."""
    sys.setrecursionlimit(RECURSION_LIMIT)
    project = current_project()
    target = args.target or project.target
    validate_target(target)
    problems = 0
    files = project.sources()
    for path in files:
        text = path.read_text(encoding="utf-8")
        for flavour in dict.fromkeys(["interpreter", target]):
            try:
                parse(text, display_path(path), flavour)
            except PKError as error:
                problems += 1
                print(error.format())
                break
    if project.entry is not None and not problems:
        try:
            compile_bundle(
                project.entry.read_text(encoding="utf-8"), target, display_path(project.entry),
                directory=project.entry.parent, program_name=project.name,
            )
        except PKError as error:
            problems += 1
            print(error.format())
    if problems:
        fail(f"\n{problems} problem(s) in {len(files)} file(s)")
    print(f"ok: {len(files)} file(s) checked for the interpreter and {target}")


def clean_command(args) -> None:
    project = current_project()
    if project.out.exists():
        shutil.rmtree(project.out)
        print(f"removed {display_path(project.out)}")
    else:
        print("nothing to clean")


# ------------------------------------------------------ dependencies / info


def add_command(args) -> None:
    project = current_project()
    folder = Path(args.path).resolve()
    name = args.name or folder.name
    try:
        load_project(folder)  # must be a real project
        relative = Path(os.path.relpath(folder, project.root)).as_posix()
        edit_dependency(project.manifest, name, relative)
        load_project(project.root)  # the edited manifest has to still be valid
    except (ProjectError, FileNotFoundError) as error:
        if isinstance(error, FileNotFoundError):
            error = ProjectError(f"there is no project at {args.path}", f"A dependency is a folder with a {MANIFEST}.")
        report(error)
    print(f"added {name} ({relative}) to {MANIFEST}")


def remove_command(args) -> None:
    project = current_project()
    try:
        edit_dependency(project.manifest, args.name, None)
    except ProjectError as error:
        report(error)
    print(f"removed {args.name} from {MANIFEST}")


def info_command(args) -> None:
    project = current_project()
    print(f"{project.name} {project.version}")
    print(f"  root          {project.root}")
    print(f"  entry         {project.entry.relative_to(project.root) if project.entry else '(library)'}")
    print(f"  target        {project.target}")
    print(f"  output        {project.out.relative_to(project.root)}")
    if project.dependencies:
        print("  dependencies")
        for name, root in project.dependencies.items():
            print(f"    {name:<12}{display_path(root)}")
