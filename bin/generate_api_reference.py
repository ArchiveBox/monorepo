# /// script
# requires-python = ">=3.13"
# ///
"""Generate the API Reference in one or more Django projects. Run with uv from the workspace root."""

import argparse
import ast
import re
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

HEADING = "## API Reference"
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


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

        def visible(node):
            return (
                not node.name.startswith("_") or node.name in {"__init__", "__call__"}
            ) and not any(
                lines[line - 2].strip() == "# api: ignore"
                for line in (node.lineno, *(d.lineno for d in node.decorator_list))
                if line > 1
            )

        for node in ast.parse(source, filename=str(path)).body:
            if not isinstance(node, (*FUNCTION, ast.ClassDef)):
                continue
            if not visible(node) or not ast.get_docstring(node):
                continue
            if isinstance(node, ast.ClassDef):
                # The class contract includes abstract hooks and callable instances
                # even when their definitions are only one-line protocol stubs.
                node.body = [
                    m for m in node.body if not isinstance(m, FUNCTION) or visible(m)
                ]
            yield relative, module, node.name, node
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, FUNCTION) and ast.get_docstring(method):
                        yield relative, module, f"{node.name}.{method.name}", method


def declaration(node):
    name = node.name
    if node.type_params:
        name += "[" + ", ".join(map(ast.unparse, node.type_params)) + "]"
    return name


def signature(node):
    if isinstance(node, ast.ClassDef):
        bases = [ast.unparse(base) for base in (*node.bases, *node.keywords)]
        header = "class " + declaration(node)
        if bases:
            header += "(" + ", ".join(bases) + ")"
        lines = ["@" + ast.unparse(d) for d in node.decorator_list]
        lines.append(header + ":")
        # These fields are part of construction or the protocol. Avoid exposing
        # Django model internals and abxbus scheduling settings as payload.
        fields = any(d.startswith("@dataclass") for d in lines) or bool(
            {"NamedTuple", "TypedDict", "Protocol", "BaseEvent"} & set(bases)
        )
        members = []
        for item in node.body:
            if isinstance(item, FUNCTION):
                members.append(signature(item))
            elif (
                fields
                and isinstance(item, ast.AnnAssign)
                and isinstance(item.target, ast.Name)
            ):
                if item.target.id.startswith("_") or (
                    "BaseEvent" in bases and item.target.id.startswith("event_")
                ):
                    continue
                members.append(ast.unparse(item))
        if not members:
            return "\n".join(lines) + " ..."
        lines.extend(
            "    " + line for member in members for line in member.splitlines()
        )
        return "\n".join(lines)

    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    head = prefix + declaration(node) + "("
    tail = ")" + (" -> " + ast.unparse(node.returns) if node.returns else "") + ": ..."
    # Wrap at parameter boundaries so annotations and defaults survive intact.
    params = list(parameters(node.args))
    args = ", ".join(params)
    if len(head + args + tail) > 92 and params:
        rows = []
        for arg in params:
            if not rows or len(rows[-1]) + len(arg) > 78:
                rows.append("    " + arg + ",")
            else:
                rows[-1] += " " + arg + ","
        args = "\n" + "\n".join(rows) + "\n"
    decorators = [
        "@" + ast.unparse(d)
        for d in node.decorator_list
        if not ast.unparse(d).startswith("lru_cache")
    ]
    return "\n".join([*decorators, head + args + tail])


def parameters(args):
    def parameter(arg, default):
        value = ast.unparse(arg)
        if default is not None:
            value += (" = " if arg.annotation else "=") + ast.unparse(default)
        return value

    positional = args.posonlyargs + args.args
    defaults = [None] * (len(positional) - len(args.defaults)) + args.defaults
    for i, (arg, default) in enumerate(zip(positional, defaults)):
        yield parameter(arg, default)
        if i + 1 == len(args.posonlyargs):
            yield "/"
    if args.vararg:
        yield "*" + ast.unparse(args.vararg)
    elif args.kwonlyargs:
        yield "*"
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        yield parameter(arg, default)
    if args.kwarg:
        yield "**" + ast.unparse(args.kwarg)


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
    project = tomllib.loads((repo / "pyproject.toml").read_text())["project"]["name"]
    package = repo / project.replace("-", "_")
    items = list(entries(repo, package))
    # Templates, browser APIs and management commands have no public Python signature.
    # A package docstring with its own headings can introduce these interfaces.
    doc = ast.get_docstring(ast.parse((package / "__init__.py").read_bytes())) or ""
    if not items and not doc:
        raise ValueError(f"No documented API in {repo}")
    counts = Counter(name for _, _, name, _ in items)
    titles = [
        name if counts[name] == 1 else f"{module}.{name}"
        for _, module, name, _ in items
    ]
    lines = []
    intro = doc if not items or doc.startswith("### ") else ""
    headings = re.findall(r"^### (.+)$", FENCE.sub("", intro), re.M)
    all_titles = titles + re.findall(r"^#{3,4} (.+)$", FENCE.sub("", intro), re.M)
    if len(set(map(anchor, all_titles))) != len(all_titles):
        raise ValueError(f"Duplicate heading in {repo}")
    links = [f"[{label}](#{anchor(label)})" for label in headings]
    modules = defaultdict(list)
    for title, (_, module, name, _) in zip(titles, items):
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
    for title, (path, module, name, node) in zip(titles, items):
        member = "." in name
        lines.append(("####" if member else "###") + f" `{title}`")
        if not member:
            lines.append(f"[`from {module} import {name}`]({path}#L{node.lineno})")
            # Keep signatures next to the import. The class block already
            # includes its methods, so each declaration appears exactly once.
            lines.append(f"```text\n{signature(node)}\n```")
        doc = ast.get_docstring(node)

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
    return (
        prose(
            "\n\n".join(lines),
            lambda text: re.sub(r"\]\((?=[\w.-]+/)", "](" + base, text),
        )
        + "\n"
    )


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
