"""Show file-based and Python contributions from the published plugin revision."""

import ast
import json
from urllib.parse import quote

from lxml.builder import E
from manual import render


def exports(module):
    # Reading source avoids importing Django, starting services or running any
    # plugin code in the Pages job. Explicit re-exports include e.g. hashes.
    for node in ast.parse(module.read_text(), filename=str(module)).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
            yield node.name, node.lineno
            if node.name == "AppConfig":
                for method in node.body:
                    if isinstance(method, ast.FunctionDef) and not method.name.startswith("_"):
                        yield "AppConfig." + method.name, method.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.asname == alias.name:
                    yield alias.name, alias.lineno
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ("MEDIA_FOLDER", "RULE_IDS"):
                    yield target.id, node.lineno


def contributions(card, body, root, revision, manifest):
    name = card.get("id")
    folder = root / name
    base = f"https://github.com/ArchiveBox/abx-plugins/blob/{revision}/abx_plugins/plugins/{name}/"
    grid = body.cssselect(".plugin-info-grid")[0]
    # An empty properties object is common for views. The upstream modal's
    # "no config.json" and "no hooks" placeholders obscure their actual UI.
    for item in grid.cssselect(".plugin-info-card"):
        if item.cssselect(".empty-state") or item.xpath('.//*[@class="note" and normalize-space(.)="None"]'):
            item.drop_tree()
    for empty in body.cssselect(".empty-state"):
        empty.drop_tree()

    def source(file, label=None, line=None):
        if not file.is_file() or not file.resolve().is_relative_to(folder.resolve()):
            raise ValueError(f"Missing plugin source: {file}")
        href = base + quote(file.relative_to(folder).as_posix()) + (f"#L{line}" if line else "")
        return E.a(label or file.name, href=href)

    def group(key, label, entries):
        if not entries:
            return
        panel = E.article({"class": "plugin-info-card", "id": key}, E.span(label), E.ul(*(E.li(e) for e in entries)))
        grid.append(panel)
        # Include view names, command names and actual module members in search.
        card.set("data-search", card.get("data-search") + " " + " ".join(panel.itertext()).lower())

    intro = body.cssselect("#description")[0]
    links = body.cssselect(".plugin-source")[0]
    links.set("href", base.replace("/blob/", "/tree/").rstrip("/"))
    files = E.div({"class": "plugin-files"})
    links.addprevious(files)
    files.extend([links, source(folder / "config.json")])
    readme = folder / "README.md"
    if readme.is_file():
        files.append(source(readme))
        paragraph = render(readme.read_text()).find("p")
        if paragraph is not None and not paragraph.xpath(".//img|.//a|.//*[@id]"):
            text = paragraph.text_content().strip()
            if len(text) > 45 and text != intro.text_content().strip():
                intro.addnext(paragraph)

    templates = folder / "templates"
    views = []
    for index in sorted(templates.glob("snapshot_list/*/index.html")):
        # Match get_snapshot_list_views: the index registers a view, not
        # the presence of a query, title or icon on its own.
        title = index.parent / "title.txt"
        label = title.read_text().strip() if title.is_file() else index.parent.name.replace("_", " ").title()
        views.append(source(index, label + " · " + index.parent.name))
    group("snapshot-list", "Snapshot list", views)
    group(
        "templates",
        "Templates",
        [source(file, file.relative_to(templates).as_posix()) for file in sorted(templates.rglob("*")) if file.is_file()],
    )

    for field in ("app_module", "presentation_module"):
        if module := manifest.get(field):
            relative = module.removeprefix(f"abx_plugins.plugins.{name}.")
            file = folder.joinpath(*relative.split(".")).with_suffix(".py")
            if not file.is_file():
                file = file.with_suffix("") / "__init__.py"
            group(field, field, [source(file, module), *(source(file, key, line) for key, line in exports(file))])

    group(
        "commands",
        "Commands",
        [source(folder / argv[0], key + " · " + " ".join(argv)) for key, argv in manifest.get("commands", {}).items()],
    )
    group("importers", "Importers", [item["title"] for item in manifest.get("importers", {}).values()])
    group(
        "agent-skills",
        "Agent skills",
        [source(folder / file, key + " · " + file) for key, file in manifest.get("agent_skills", {}).items()],
    )
    group(
        "static",
        "Static files",
        [
            source(file, file.relative_to(folder / "static").as_posix())
            for file in sorted((folder / "static").rglob("*"))
            if file.suffix in (".js", ".mjs", ".css")
        ],
    )
    # Preserve the manifest's own names for registrations without scripts.
    fields = []
    for key, value in manifest.items():
        if not value or not (
            key.startswith("snapshot_")
            or key
            in {
                "agent_tools",
                "search_operators",
                "search_scan",
                "archive_result_aliases",
                "file_preview_extensions",
                "default_output_path",
                "replay_assets",
                "replay_document_patterns",
                "hook_output_groups",
                "required_plugin_fallbacks",
                "crawler_output_paths",
                "x-chrome-extension-load",
            }
        ):
            continue
        fields.append(E.div(E.code(key), " ", value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)))
    group("config-json", "config.json", fields)
    if not body.cssselect(".config-table"):
        files.set("id", "configuration")
