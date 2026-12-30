# /// script
# requires-python = ">=3.13"
# ///
"""Generate the API Reference in one or more Django projects. Run with uv from the workspace root."""

import argparse
import ast
import re
from collections import Counter
from pathlib import Path

HEADING = "## API Reference"
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


def entries(repo):
    # Reading source keeps generation independent of Django setup and optional dependencies.
    for path in sorted((repo / repo.name.replace("-", "_")).rglob("*.py")):
        relative = path.relative_to(repo)
        if (
            {"test", "tests"} & set(relative.parts)
            or path.name.startswith("test_")
            or path.name.endswith("_test.py")
        ):
            continue
        module = ".".join(relative.with_suffix("").parts).removesuffix(".__init__")
        source = path.read_text()
        lines = source.splitlines()

        def documented(node):
            # A method with only a docstring needs to keep its body.
            return ast.get_docstring(node) and not any(
                lines[line - 2].strip() == "# api: ignore"
                for line in (node.lineno, *(d.lineno for d in node.decorator_list))
                if line > 1
            )

        for node in ast.parse(source, filename=str(path)).body:
            if not isinstance(node, (*FUNCTION, ast.ClassDef)):
                continue
            if documented(node):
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
            if any(d.startswith("dataclass") for d in decorators) or any(
                ast.unparse(b) == "NamedTuple" for b in node.bases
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
        if arg.arg != "logger" or default is None
    )
    if args.kwarg:
        values.append("**" + parameter(args.kwarg, None))
    return values


def anchor(name):
    return re.sub(r"[^\w -]", "", name.lower()).replace(" ", "-")


def reference(repo):
    items = list(entries(repo))
    # Templates, browser APIs and management commands have no public Python signature.
    # A package docstring with its own headings can introduce these interfaces.
    package = repo / repo.name.replace("-", "_") / "__init__.py"
    doc = ast.get_docstring(ast.parse(package.read_bytes())) or ""
    if not items and not doc:
        raise ValueError(f"No documented API in {repo}")
    counts = Counter(name for _, _, name, _ in items)
    titles = [
        name if counts[name] == 1 else f"{module}.{name}"
        for _, module, name, _ in items
    ]
    lines = [HEADING]
    intro = doc if not items or doc.startswith("### ") else ""
    headings = re.findall(r"^### (.+)$", intro, re.M)
    all_titles = titles + re.findall(r"^#{3,4} (.+)$", intro, re.M)
    if len(set(map(anchor, all_titles))) != len(all_titles):
        raise ValueError(f"Duplicate heading in {repo}")
    links = [f"[{label}](#{anchor(label)})" for label in headings] + [
        f"[`{title}`](#{anchor(title)})"
        for title, (_, _, name, _) in zip(titles, items)
        if "." not in name
    ]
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

        lines.append(re.sub(r"(?<!\x5b)`([\w.]+(?:\(\))?)`", link, doc))
        sig = signature(node)
        if sig:
            lines.append(f"```python\n{sig}\n```" if "\n" in sig else f"`{sig}`")
    return "\n\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repos", type=Path, nargs="+")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stale = False
    for repo in args.repos:
        repo = repo.resolve()
        path = repo / "README.md"
        original = path.read_bytes() if path.exists() else b""
        # Only replace our own section. Never discard hand-written documentation.
        before, _, after = original.partition(f"{HEADING}\n".encode())
        if HEADING.encode() in before or re.search(rb"^#{1,2} ", after, re.M):
            raise ValueError(f"Unmanaged section in {path}")
        gap = (
            b""
            if not before or before.endswith(b"\n\n")
            else b"\n"
            if before.endswith(b"\n")
            else b"\n\n"
        )
        updated = before + gap + reference(repo).encode()
        if updated != original:
            stale = True
            print(path)
            if not args.check:
                path.write_bytes(updated)
    if stale and args.check:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
