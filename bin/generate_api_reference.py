# /// script
# requires-python = ">=3.13"
# dependencies = ["ruff==0.17.8"]
# ///
"""Generate the API Reference in one or more Django projects. Run with uv from the workspace root."""

import argparse
import ast
import re
import subprocess
import tomllib
from collections import Counter, defaultdict
from copy import copy
from pathlib import Path

HEADING = "## API Reference"
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
# Construction, calling and container access are public operations even
# though their Python method names begin with underscores.
SPECIAL_METHODS = {
    "__init__",
    "__call__",
    "__getitem__",
    "__setitem__",
    "__contains__",
    "__len__",
}


def entries(repo, package):
    # Reading source keeps generation independent of Django setup and optional dependencies.
    for path in sorted(package.rglob("*.py")):
        relative = path.relative_to(repo)
        if (
            {"test", "tests", "migrations"} & set(relative.parts)
            or any(
                part.startswith("_") and part != "__init__.py"
                for part in relative.parts
            )
            or path.name.startswith("test_")
            or path.name.endswith("_test.py")
        ):
            continue
        module = ".".join(relative.with_suffix("").parts).removesuffix(".__init__")
        source = path.read_text()
        lines = source.splitlines()

        tree = ast.parse(source, filename=str(path))
        # A docstring adds an explanation. It must never decide whether a
        # public declaration is discoverable, including one-line protocols.
        exports = None
        for statement in tree.body:
            if isinstance(statement, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in statement.targets
            ):
                exports = set(ast.literal_eval(statement.value))

        def visible(node):
            return not any(
                lines[line - 2].strip() == "# api: ignore"
                for line in (
                    node.lineno,
                    *(d.lineno for d in getattr(node, "decorator_list", ())),
                )
                if line > 1
            )

        overloads = defaultdict(list)
        for node in tree.body:
            if not isinstance(node, (*FUNCTION, ast.ClassDef, ast.TypeAlias)):
                continue
            name = node.name.id if isinstance(node, ast.TypeAlias) else node.name
            public = (
                name in exports if exports is not None else not name.startswith("_")
            )
            if not public or not visible(node):
                continue
            if isinstance(node, FUNCTION) and any(
                ast.unparse(d) in {"overload", "typing.overload"}
                for d in node.decorator_list
            ):
                overloads[name].append(node)
                continue
            if isinstance(node, ast.ClassDef):
                node.body = [
                    m
                    for m in node.body
                    if not isinstance(m, FUNCTION)
                    or (
                        visible(m)
                        and (m.name in SPECIAL_METHODS or not m.name.startswith("_"))
                    )
                ]
            yield relative, module, name, node, overloads[name]
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, FUNCTION) and ast.get_docstring(method):
                        yield relative, module, f"{name}.{method.name}", method, ()


def signature(node):
    # Let Python preserve positional-only markers, generics, annotations and
    # defaults. Never copy an implementation into a signature.
    if isinstance(node, ast.TypeAlias):
        return node
    stub = copy(node)
    stub.body = [ast.Expr(value=ast.Constant(value=Ellipsis))]
    if isinstance(node, FUNCTION):
        stub.decorator_list = [
            d for d in node.decorator_list if not ast.unparse(d).startswith("lru_cache")
        ]
        return stub

    bases = {ast.unparse(b) for b in node.bases}
    fields = any(
        ast.unparse(d).startswith("dataclass") for d in node.decorator_list
    ) or bool({"NamedTuple", "TypedDict", "Protocol", "BaseEvent"} & bases)
    members = []
    for item in node.body:
        if isinstance(item, FUNCTION):
            members.append(signature(item))
        elif (
            fields
            and isinstance(item, ast.AnnAssign)
            and isinstance(item.target, ast.Name)
        ):
            # Bus scheduling settings describe dispatch and are shared across events.
            if not item.target.id.startswith("_") and not (
                "BaseEvent" in bases and item.target.id.startswith("event_")
            ):
                members.append(item)
        elif "models.TextChoices" in bases and isinstance(item, ast.Assign):
            members.append(item)
    if members:
        stub.body = members
    return stub


def anchor(name):
    return re.sub(r"[^\w -]", "", name.lower()).replace(" ", "-")


# Keep examples verbatim. A Python comment at the start of a line can look
# exactly like a Markdown heading, and links inside code render as literal text.
FENCE = re.compile(
    r"(^[ ]{0,3}(?:`{3,}|~{3,})[^\n]*\n.*?^[ ]{0,3}(?:`{3,}|~{3,})[ \t]*$)", re.M | re.S
)


def prose(text, transform):
    return "".join(
        part if i % 2 else transform(part) for i, part in enumerate(FENCE.split(text))
    )


def reference(repo):
    settings = tomllib.loads((repo / "pyproject.toml").read_text())
    project = settings["project"]["name"]
    package = repo / project.replace("-", "_")
    items = list(entries(repo, package))
    # Templates, browser APIs and management commands have no public Python signature.
    # A package docstring with its own headings can introduce these interfaces.
    doc = ast.get_docstring(ast.parse((package / "__init__.py").read_bytes())) or ""
    if not items and not doc:
        raise ValueError(f"No documented API in {repo}")
    counts = Counter(name for _, _, name, _, _ in items)
    titles = [
        name if counts[name] == 1 else f"{module}.{name}"
        for _, module, name, _, _ in items
    ]
    lines = []
    intro = doc if not items or doc.startswith("### ") else ""
    headings = re.findall(r"^### (.+)$", FENCE.sub("", intro), re.M)
    all_titles = titles + re.findall(r"^#{3,4} (.+)$", FENCE.sub("", intro), re.M)
    if len(set(map(anchor, all_titles))) != len(all_titles):
        raise ValueError(f"Duplicate heading in {repo}")
    links = [f"[{label}](#{anchor(label)})" for label in headings]
    modules = defaultdict(list)
    for title, (_, module, name, _, _) in zip(titles, items):
        if "." not in name:
            modules[module].append(f"[`{title}`](#{anchor(title)})")
    # Long indexes are easier to scan by module than as one paragraph.
    if len(modules) > 1 and sum(map(len, modules.values())) > 10:
        if links:
            lines.append(" · ".join(links))
        lines.append(
            "\n".join(
                f"- `{module.removeprefix(package.name + '.')}` · "
                + " · ".join(entries)
                for module, entries in modules.items()
            )
        )
    else:
        for group in modules.values():
            links.extend(group)
        if len(links) > 1:
            lines.append(" · ".join(links))
    if intro:
        lines.append(intro)
    for title, (path, module, name, node, overloads) in zip(titles, items):
        member = "." in name
        lines.append(("####" if member else "###") + f" `{title}`")
        if not member:
            lines.append(f"[`from {module} import {name}`]({path}#L{node.lineno})")
        # A direct link to a method should show its signature without making
        # the reader scroll back through the entire class.
        code = "\n".join(ast.unparse(signature(n)) for n in (*overloads, node))
        lines.append(f"```python\n{code}\n```")
        doc = None if isinstance(node, ast.TypeAlias) else ast.get_docstring(node)
        if not doc:
            continue

        # Keep references readable in Python help, and link only unambiguous names.
        def link(match):
            target = match[1].removesuffix("()")
            if counts[f"{name.split('.')[0]}.{target}"]:
                target = f"{name.split('.')[0]}.{target}"
            if target != name and counts[target] == 1:
                return f"[{match[0]}](#{anchor(target)})"
            return match[0]

        lines.append(
            prose(doc, lambda text: re.sub(r"(?<!\x5b)`([\w.]+(?:\(\))?)`", link, text))
        )
    # Package metadata also renders on PyPI, where relative repository links break.
    base = f"https://github.com/ArchiveBox/{project}/blob/main/"
    markdown = (
        prose(
            "\n\n".join(lines),
            lambda text: re.sub(r"\]\((?=[\w.-]+/)", "](" + base, text),
        )
        + "\n"
    )
    # Keep GitHub syntax highlighting and the repositories’ Markdown format
    # checks in agreement. Isolate the formatter from project configuration.
    return subprocess.run(
        [
            "ruff",
            "format",
            "--isolated",
            "--line-length",
            str(settings.get("tool", {}).get("ruff", {}).get("line-length", 88)),
            "--stdin-filename",
            "README.md",
            "-",
        ],
        input=markdown,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repos", type=Path, nargs="+")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stale = False
    for repo in args.repos:
        repo = repo.resolve()
        path = repo / "README.md"
        original = path.read_bytes()
        before, found, after = original.partition((HEADING + "\n").encode())
        # Never consume a handwritten section following the generated one.
        if (
            not found
            or (before and not before.endswith(b"\n"))
            or re.search(r"^#{1,2} ", FENCE.sub("", after.decode()), re.M)
        ):
            raise ValueError(f"Missing or unmanaged section in {path}")
        updated = before + found + b"\n" + reference(repo).encode()
        if updated != original:
            stale = True
            print(f"Stale API reference in {path}" if args.check else path)
            if not args.check:
                path.write_bytes(updated)
    if stale and args.check:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
