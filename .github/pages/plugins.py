"""Show file-based and Python contributions from the published plugin revision."""

import ast
import json
import re
import shutil
from copy import deepcopy
from urllib.parse import quote, unquote, urlsplit

from lxml.builder import E
from lxml import etree
from PIL import Image
from manual import render


def plugin_metadata(doc, path, home, graph):
    """Use the final page's links, headings and published image for both previews and search."""
    page = graph[-1]
    url = page["url"]
    heading = doc.find(".//main//h1")
    name = heading.text_content().strip()
    image = page["image"]
    alt = doc.xpath('//main//img[@src=$src]/@alt', src=urlsplit(image).path)
    if page["@type"] == "TechArticle":
        # Keep the page and article distinct so breadcrumbs describe the
        # navigation hierarchy and the plugin is the subject of the article.
        article = page
        article["@id"] = url + "#article"
        article["headline"] = name
        article["mainEntityOfPage"] = {"@id": url}
        page = {"@type": "WebPage", "@id": url, "url": url, "name": article["name"], "mainEntity": {"@id": article["@id"]}}
        graph.append(page)
        if doc.cssselect("article#plugin-gallery"):
            plugin = {
                "@type": "SoftwareApplication",
                "@id": url + "#plugin",
                "name": name,
                "url": url,
                "applicationSuite": "ArchiveBox",
                "description": article["description"],
            }
            if alt:
                plugin["screenshot"] = image
            article["about"] = plugin
    else:
        # Use the visible order, including the resources menu. The search
        # dropdown is populated on demand and is not part of either list.
        items = []
        for link in doc.cssselect("a.plugin-card, .resource-links li a"):
            label = link.find(".//h3") if "plugin-card" in link.classes else link
            items.append({"@type": "ListItem", "position": len(items) + 1, "name": label.text_content().strip(), "url": home + link.get("href")})
        page["@type"] = "CollectionPage"
        page["mainEntity"] = {"@type": "ItemList", "numberOfItems": len(items), "itemListElement": items}

    if path != "/plugins/":
        trail = [("ArchiveBox", "/"), ("Plugins", "/plugins/")]
        if path.startswith("/plugins/resources/") and path != "/plugins/resources/":
            trail.append(("Plugin resources", "/plugins/resources/"))
        trail.append((name, path))
        menu = E.ol()
        crumbs = []
        for position, (label, href) in enumerate(trail, 1):
            menu.append(E.li(E.a(label, href=href) if href != path else E.span({"aria-current": "page"}, label)))
            crumbs.append({"@type": "ListItem", "position": position, "name": label, "item": home + href})
        parent = heading.getparent()
        target = parent if parent.tag in ("header", "nav") else heading
        target.addprevious(E.nav({"aria-label": "Breadcrumb", "class": "breadcrumbs"}, menu))
        page["breadcrumb"] = {"@type": "BreadcrumbList", "itemListElement": crumbs}


def verify_plugin_metadata(doc, url, page):
    """Check the serialized links against the published list and navigation."""
    if page["@type"] == "CollectionPage":
        links = doc.cssselect("a.plugin-card, .resource-links li a")
        items = page["mainEntity"]["itemListElement"]
        if not items or [urlsplit(item["url"]).path for item in items] != [link.get("href") for link in links]:
            raise ValueError("Incorrect catalog links on " + url)
    if urlsplit(url).path != "/plugins/" and page["breadcrumb"]["itemListElement"][-1]["item"] != url:
        raise ValueError("Incorrect breadcrumb on " + url)


def resources(site, shell, links, source, date):
    # Render the Markdown checked out alongside the plugins so examples and
    # relative links refer to the same Git revision as the live catalog.
    directory = site.plugin_root.parents[1] / "docs/resources"
    prefix = "/plugins/resources/"
    pages = {
        slug: render((directory / (slug + ".md")).read_text())
        for slug in ("specification", "lifecycle-and-hooks", "runtime-configuration", "templates", "django-models")
    }
    menu = E.ul()
    for slug, article in pages.items():
        menu.append(E.li(E.a(article.findtext("h1"), href="./resources/" + slug + "/")))
        for a in article.cssselect("a[href]"):
            path, _, fragment = a.get("href").partition("#")
            if path.endswith(".md") and not urlsplit(path).scheme:
                target = path.removeprefix("./").removesuffix(".md")
                a.set("href", "./resources/" + target + "/" + ("#" + fragment if fragment else ""))

    doc = deepcopy(shell)
    main = doc.find("body/main")
    main.clear()
    main.set("class", "catalog")
    links[0].insert(0, E.nav({"class": "resource-links"}, E.h1("Plugin resources"), deepcopy(menu)))
    main.append(links)
    site.write(
        doc,
        prefix,
        source,
        date,
        title="Plugin resources · ArchiveBox",
        description="Build ArchiveBox plugins with the plugin specification, hook lifecycle, runtime configuration, templates, and Django models.",
    )

    for slug, article in pages.items():
        doc = deepcopy(shell)
        doc.find("head").append(E.link(rel="stylesheet", href="https://archivebox.io/manual.css"))
        main = doc.find("body/main")
        main.clear()
        main.set("class", "manual")
        main.append(article)
        repo = "https://github.com/ArchiveBox/abx-plugins/blob/main/docs/resources/"
        main.append(
            E.aside(
                E.strong(E.a("Plugin resources", href="./resources/")),
                deepcopy(menu),
                E.a(slug + ".md", href=repo + slug + ".md"),
            )
        )
        site.write(doc, prefix + slug + "/", source, date, title=article.findtext("h1") + " · ArchiveBox Plugins", article=True)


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


def input_domains(config):
    patterns = list(config.get("urls", ()))
    for hook in config.get("hooks", {}).values():
        patterns.extend(hook.get("urls", ()))
    return {host.removeprefix("*.") for pattern in patterns if (host := urlsplit(pattern).hostname) and host != "*"}


def plugin_commands(folder, manifest):
    yield from manifest.get("commands", {}).items()
    for file in sorted((folder / "commands").glob("*")):
        if not file.name.startswith(".") and file.is_file() and file.stat().st_mode & 0o111:
            yield file.stem, [file.relative_to(folder).as_posix()]


def plugin_modules(folder):
    for key in ("app", "apps", "cards", "previewers", "viewers", "staticfiles", "documents", "downloads", "middleware", "urls", "api", "limits", "services", "admin", "views"):
        for file in (folder / f"{key}.py", folder / key / "__init__.py"):
            if file.is_file():
                yield key, file
                break


def contributions(card, body, root, revision, manifest):
    name = card.get("id")
    if domains := input_domains(manifest):
        hosts = " ".join(sorted(domains)).lower()
        card.set("data-domains", hosts)
        card.set("data-search", card.get("data-search") + " " + hosts)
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
    for index in sorted(templates.glob("viewers/*.html")):
        views.append(source(index, index.stem))
    group("viewer-templates", "Viewer templates", views)
    group(
        "templates",
        "Templates",
        [source(file, file.relative_to(templates).as_posix()) for file in sorted(templates.rglob("*")) if file.is_file()],
    )

    for key, file in plugin_modules(folder):
        group(key, file.relative_to(folder).as_posix(), [source(file), *(source(file, name, line) for name, line in exports(file))])

    group(
        "commands",
        "Commands",
        [source(folder / argv[0], key + " · " + " ".join(argv)) for key, argv in plugin_commands(folder, manifest)],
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
                "previewers",
                "default_output_path",
                "static_assets",
                "document_patterns",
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


def screenshots(root, manifests, output):
    """Collect bundled examples and related views already in the Core gallery."""

    def slug(value):
        return re.sub("[^a-z0-9]+", "-", value.lower()).strip("-")

    owners = {}
    labels = {}
    folders = {}
    shots = {name: {} for name in manifests}
    for name, config in manifests.items():
        for label in (name, config["title"]):
            folders[slug(label).replace("-", "")] = name
        recipe_path = root / name / "screenshot.json"
        recipe = json.loads(recipe_path.read_text()) if recipe_path.is_file() else {}
        library = recipe.get("library", {})
        for view in (
            f"Snapshot View ({name})",
            recipe.get("view"),
            recipe.get("settings_example", {}).get("view"),
            library.get("output_view"),
            library.get("settings_view"),
            *(item["name"] for item in recipe.get("outputs", [])),
        ):
            if view:
                owners[slug(view)] = name
                labels[slug(view)] = view

    # The longest matching recipe owns related views (e.g. import history)
    # without claiming another plugin's more specific view, such as chrome-mhtml.
    for item in json.loads((output / "screenshots/screenshots.json").read_text()):
        key = item["id"]
        while key and key not in owners:
            key = key.rpartition("-")[0]
        if key:
            shots[owners[key]][item["file"]] = ("/screenshots/" + item["file"], item["description"])

    # The catalog generator copies only its lead triplet. Include the remaining
    # files directly from Git, preferring plugin-owned copies of the same view.
    bundle = root.parents[1] / "docs/screenshots"
    for file in sorted(bundle.rglob("*")):
        if file.suffix.lower() not in (".png", ".webp", ".jpg", ".jpeg", ".gif"):
            continue
        folder, relative = file.relative_to(bundle).as_posix().split("/", 1)
        name = folders.get(slug(folder).replace("-", ""))
        if not name:
            continue
        target = output / "plugins/screenshots" / name / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(file, target)
        view, _, variant = file.stem.rpartition("-")
        if (
            "/" in relative
            and view == f"snapshot-view-{name}"
            and (name == "git" or file.parent.name in input_domains(manifests[name]))
        ):
            label = "Git repository" if name == "git" else "Discussion"
            description = f"{label} — {file.parent.name} — {variant}"
        elif relative in shots[name]:
            description = shots[name][relative][1]
        elif view in labels:
            description = labels[view] + " — " + variant
        else:
            description = (
                file.stem if "." in file.stem else file.stem.replace("-", " ").capitalize().replace("Github ", "GitHub ")
            )
        shots[name][relative] = ("/plugins/screenshots/" + name + "/" + quote(relative), description)
    for name, config in manifests.items():
        folder = root / name
        # The issue hook owns the discussion, while Git owns the checkout.
        # Match the host recorded in the capture directory against the actual
        # hook domains so e.g. Codeberg follows Gitea without a second image.
        domains = input_domains(config)
        for file, example in shots.get("git", {}).items():
            host, _, image = file.partition("/")
            if host in domains and image.startswith("snapshot-view-git-"):
                shots[name][file] = example
        # Importer setup instructions point to screenshots beside the plugin code.
        for step in config.get("importers_setup", []):
            relative = step.get("image")
            if not relative:
                continue
            file = folder / relative
            if ".." in file.parts or not file.resolve().is_relative_to(folder.resolve()):
                raise ValueError(f"Invalid setup image for {name}: {relative}")
            target = output / "plugins/screenshots" / name / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
            shots[name][relative] = (
                "/plugins/screenshots/" + name + "/" + quote(relative),
                step.get("image_alt") or step["title"],
            )
    return shots


def render_screenshots(body, shots, title, destination):
    # Preserve the primary view and device order for previews and Open Graph.
    primary = [urlsplit(src).path.rsplit("/", 1)[-1] for src in body.xpath(".//img/@data-screenshot-src")]
    for group in body.cssselect(".plugin-screenshots"):
        group.drop_tree()
    if not shots:
        return
    devices = {"desktop": 0, "tablet": 1, "mobile": 2}

    # Keep the main discussion and its repository together, then group
    # additional hosts with their own discussion before the Git full card.
    hosts = {file.split("/")[0] for file in shots if f"/snapshot-view-{destination.name}-" in file}

    def order(file):
        view, _, device = file.rsplit(".", 1)[0].rpartition("-")
        host, _, slot = view.partition("/")
        return (
            primary.index(file) if file in primary else len(primary),
            host if host in hosts else "",
            slot == "snapshot-view-git",
            view,
            devices.get(device, 3),
            file,
        )

    gallery = E.div({"class": "plugin-screenshots", "id": "screenshots"})
    captures = []
    for i, file in enumerate(sorted(shots, key=order)):
        if i % 3 == 0:
            row = E.div()
            gallery.append(row)
        path, caption = shots[file]
        screen = file.rsplit(".", 1)[0].replace("/", "-")
        description = caption if caption.startswith(title + " — ") else title + " — " + caption
        captures.append({"id": screen, "description": description, "file": path})
        # Use each capture's intrinsic aspect ratio as its share of the row.
        # All three images end up equally tall, with no crop or letterboxing.
        asset = destination.parents[1] / unquote(path.lstrip("/"))
        if asset.suffix == ".svg":
            svg = etree.parse(str(asset), etree.XMLParser(resolve_entities=False)).getroot()
            width, height = map(int, svg.get("viewBox").split()[2:])
        else:
            with Image.open(asset) as image:
                width, height = image.size
        row.append(
            E.figure(
                {"style": f"--ratio:{width / height:.5f}"},
                E.a(
                    E.img(
                        src="https://archivebox.io" + path,
                        width=str(width),
                        height=str(height),
                        alt=description,
                        loading="lazy",
                        decoding="async",
                    ),
                    href="https://archivebox.io" + path,
                    target="_blank",
                    rel="noreferrer",
                ),
                E.figcaption(caption),
                id=screen,
            )
        )
    body.cssselect(".plugin-info-grid")[0].addprevious(gallery)
    destination.mkdir(exist_ok=True)
    (destination / "screenshots.json").write_text(json.dumps(captures, indent=2, ensure_ascii=False) + "\n")
