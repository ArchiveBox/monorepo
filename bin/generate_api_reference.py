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

        def documented(node):
            # A method with only a docstring needs to keep its body.
            return (
                not node.name.startswith("_")
                and ast.get_docstring(node)
                and not any(
                    lines[line - 2].strip() == "# api: ignore"
                    for line in (node.lineno, *(d.lineno for d in node.decorator_list))
                    if line > 1
                )
            )

        for node in ast.parse(source, filename=str(path)).body:
            if not isinstance(node, (*FUNCTION, ast.ClassDef)):
                continue
            if not documented(node):
                continue
            yield relative, module, node.name, node
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, FUNCTION) and documented(method):
                        yield relative, module, f"{node.name}.{method.name}", method


def signature(node):
    # Prefer short typed signatures. Keep every parameter and default even when
    # nested type annotations would otherwise fill most of a phone screen.
    name = node.name
    if isinstance(node, ast.ClassDef):
        init = next(
            (f for f in node.body if isinstance(f, FUNCTION) and f.name == "__init__"),
            None,
        )
        if not init:
            decorators = [ast.unparse(d) for d in node.decorator_list]
            bases = {ast.unparse(b) for b in node.bases}
            if "BaseEvent" in bases:
                # Show the application payload, omitting bus scheduling metadata.
                return wrap(
                    name,
                    ["*"]
                    + [
                        ast.unparse(field)
                        for field in node.body
                        if isinstance(field, ast.AnnAssign) and field.value is None
                    ],
                )
            if (
                any(d.startswith("dataclass") for d in decorators)
                or "NamedTuple" in bases
            ):
                params = ["*"] if any("kw_only=True" in d for d in decorators) else []
                for field in node.body:
                    if not isinstance(field, ast.AnnAssign) or not isinstance(
                        field.target, ast.Name
                    ):
                        continue
                    value = ast.unparse(field.value) if field.value else ""
                    if "init=False" in value or ast.unparse(
                        field.annotation
                    ).startswith("ClassVar"):
                        continue
                    value = re.sub(r"field\(default_factory=(\w+)\)", r"\1()", value)
                    params.append(field.target.id + ("=" + value if value else ""))
                return wrap(name, params)
            return ""
        node = init
    if isinstance(node, ast.AsyncFunctionDef):
        name = "async " + name
    if any(
        ast.unparse(d) in ("property", "cached_property") for d in node.decorator_list
    ):
        return ""
    result = (
        " -> " + ast.unparse(node.returns)
        if node.returns and node.name != "__init__"
        else ""
    )
    typed = name + "(" + ", ".join(parameters(node.args, True)) + ")" + result
    return typed if len(typed) <= 84 else wrap(name, parameters(node.args, False))


def wrap(name, params):
    line = name + "(" + ", ".join(params) + ")"
    if len(line) <= 84:
        return line
    rows = []
    for arg in params:
        if not rows or len(rows[-1]) + len(arg) > 76:
            rows.append("    " + arg + ",")
        else:
            rows[-1] += " " + arg + ","
    return name + "(\n" + "\n".join(rows) + "\n)"


def parameters(args, typed):
    # Split only at argument boundaries. Defaults can themselves contain commas.
    values = []
    positional = args.posonlyargs + args.args
    defaults = [None] * (len(positional) - len(args.defaults)) + args.defaults

    def parameter(arg, default):
        value = ast.unparse(arg) if typed else arg.arg
        if default is not None:
            value += (" = " if typed and arg.annotation else "=") + ast.unparse(default)
        return value

    for i, (arg, default) in enumerate(zip(positional, defaults)):
        if i == 0 and arg.arg in ("self", "cls"):
            continue
        values.append(parameter(arg, default))
        if i + 1 == len(args.posonlyargs):
            values.append("/")
    if args.vararg:
        values.append("*" + parameter(args.vararg, None))
    elif args.kwonlyargs:
        values.append("*")
    values.extend(
        parameter(arg, default)
        for arg, default in zip(args.kwonlyargs, args.kw_defaults)
    )
    if args.kwarg:
        values.append("**" + parameter(args.kwarg, None))
    return values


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
        sig = signature(node)
        if sig:
            # Signatures describe parameters. Only runnable examples should be
            # parsed and reformatted as Python by the project’s Markdown formatter.
            lines.append(f"```text\n{sig}\n```" if "\n" in sig else f"`{sig}`")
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
        heading = HEADING
        # Some packages publish the reference on a dedicated page linked by
        # the README. Only update an existing page, never create a new section.
        if b"[API reference](API.md)" in original:
            path = repo / "API.md"
            original = path.read_bytes()
            heading = "# API reference"
        before, found, after = original.partition((heading + "\n").encode())
        if (
            not found
            or (before and not before.endswith(b"\n"))
            or re.search(
                rf"^#{{1,{heading.index(' ')}}} ", FENCE.sub("", after.decode()), re.M
            )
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
