"""Render existing wiki, README, comparison and MDX content into the Core layout."""

import re
import json
from urllib.parse import urljoin, urlsplit
import shutil
import subprocess
from copy import deepcopy

from pathlib import Path
from urllib.parse import unquote

import nh3
from cmarkgfm import github_flavored_markdown_to_html, Options
from lxml import html
from lxml.builder import E
import deepwiki

WIKI = {
    "home": "/docs/",
    "quickstart": "/guide/quickstart/",
    "install": "/guide/install/",
    "docker": "/guide/docker/",
    "osint-preservation": "/guide/osint-research/",
    "archiving-urls-from-google-sheets": "/guide/google-sheets/",
    "setting-up-storage": "/guide/storage-setup/",
    "setting-up-authentication": "/guide/auth-setup/",
    "setting-up-search": "/guide/search-setup/",
    "rules-engine": "/reference/rules-engine/",
    "configuration": "/reference/configuration/",
    "security-overview": "/reference/security/",
    "usage": "/reference/usage/",
    "archivebox-architecture-diagrams": "/reference/architecture/",
}
HOME = "https://archivebox.io"


def wiki_url(name, fragment=""):
    key = unquote(name).removesuffix(".md").replace(" ", "-").lower() or "home"
    path = WIKI.get(key)
    if fragment:
        fragment = unquote(fragment).lower().replace("️", "").strip("-")
        if key == "upgrading-or-merging-archives":
            if fragment.startswith("upgrading-with-"):
                return "/guide/upgrading/#" + fragment
            if fragment.startswith(("filesystem-", "database-migrations-")):
                return "/guide/troubleshooting/#" + fragment
            return "/guide/troubleshooting/#database"
        moved = {
            ("configuration", "ldap"): "/reference/configuration/#ldap-settings",
            ("configuration", "puid--pgid"): "/docs/dev/Configuration.html#puid-pgid",
            ("configuration", "custom_templates_dir"): "/docs/dev/Configuration.html#custom-templates-dir",
            ("configuration", "save_archive_dot_org"): "/plugins/archivedotorg/#ARCHIVEDOTORG_ENABLED",
            ("configuration", "curl_user_agent"): "/reference/configuration/#USER_AGENT",
            ("install", "manual-setup"): "/guide/install/#option-c-bare-metal-setup",
            ("install", "option-b-automatic-setup-script"): "/install/",
            ("install", "dependencies"): "/guide/install/#3-install-runtime-dependencies-using-archivebox-install",
            (
                "security-overview",
                "archiving-private-content",
            ): "/reference/security/#archiving-content-behind-log-ins--advanced-users-only",
            ("security-overview", "do-not-run-as-root"): "/reference/security/#run-archivebox-as-an-unprivileged-user",
            ("security-overview", "stealth-mode"): "/reference/security/#things-to-watch-out-for",
            (
                "troubleshooting",
                "sqlite-database-is-locked",
            ): "/guide/troubleshooting/#database-and-filesystem-contention-issues-when-running-multiple-archivebox-processes",
            ("home", "can-save-these-things-for-each-site"): "/reference/output-types/",
        }
        if (key, fragment) in moved:
            return moved[key, fragment]
    if key == "setting-up-authentication" and fragment == "rest-api":
        return "/reference/rest-api/"
    if key == "usage" and fragment.lower() == "disk-layout":
        return "/reference/data-layout/"
    return path + ("#" + fragment if fragment else "") if path else None


def register(wiki):
    for path in wiki.glob("*.md"):
        if not path.name.startswith("_") and path.name != "README.md":
            key = path.stem.lower()
            WIKI.setdefault(key, "/guide/" + key + "/")
    for path in (wiki / "compare").glob("*-vs-ArchiveBox.md"):
        WIKI[path.stem.lower()] = "/compare/" + path.stem + "/"


def section(text, heading):
    start = re.search(r"^(#{2,4}) +" + re.escape(heading) + r".*$", text, re.M)
    if not start:
        raise ValueError(heading)
    return re.split(r"^#{1," + str(len(start[1])) + r"} ", text[start.end() :], maxsplit=1, flags=re.M)[0]


def render(text):
    # The GitHub wiki uses both [[Page]] and [[Label|Page]] links. Leave code
    # fences alone, and sanitize raw wiki HTML before hosting it on archivebox.io.
    def wikilink(match):
        parts = match[1].split("|")
        return f"[{parts[0]}]({parts[-1].replace(' ', '-')})"

    parts = text.split("```")
    for index in range(0, len(parts), 2):
        parts[index] = re.sub(r"\[\[([^\]\n]+)\]\]", wikilink, parts[index])
    body = github_flavored_markdown_to_html("```".join(parts), options=Options.CMARK_OPT_UNSAFE)
    attrs = {key: set(values) for key, values in nh3.ALLOWED_ATTRIBUTES.items()}
    attrs.setdefault("*", set()).update({"id", "align", "class", "name", "width", "height", "open"})
    # cmark-gfm puts a fenced block's language on the pre element.
    attrs.setdefault("pre", set()).add("lang")
    body = nh3.clean(body, attributes=attrs, link_rel=None)
    article = html.fragment_fromstring(body, create_parent="article")
    ids = set(article.xpath(".//@id"))
    for heading in article.xpath(".//h1|.//h2|.//h3|.//h4|.//h5|.//h6"):
        slug = re.sub(r"[^\w -]", "", heading.text_content().lower()).strip().replace(" ", "-")
        if not heading.get("id"):
            key = slug
            index = 0
            while key in ids:
                index += 1
                key = f"{slug}-{index}"
            ids.add(key)
            heading.set("id", key)
        for option in heading.cssselect("code"):
            key = option.text_content()
            if re.fullmatch("[A-Z][A-Z0-9_]+", key) and key not in ids:
                option.set("id", key)
                ids.add(key)
    for link in article.cssselect("a[href]"):
        raw = link.get("href")
        name, _, fragment = raw.partition("#")
        if name == "Personas.md":
            link.set("href", "https://github.com/ArchiveBox/ArchiveBox/wiki/Personas")
        if name and (path := wiki_url(name, fragment)):
            link.set("href", HOME + path)
    for img in article.cssselect("img[src]"):
        if img.get("src").removeprefix("./").startswith("screenshots/"):
            img.set("src", "/docs/" + img.get("src").removeprefix("./"))
    return article


def documents(site, args):
    def date(directory):
        return subprocess.check_output(["git", "log", "-1", "--format=%cI"], cwd=directory, text=True).strip()

    wiki = args.wiki
    wiki_date = date(wiki)
    readme = (args.archivebox / "README.md").read_text()
    shell = deepcopy(site.template)
    main = shell.cssselect("main")[0]
    main.clear()
    main.set("class", "manual")
    main.set("id", "manual")
    for script in shell.xpath('//script[not(contains(@src,"chrome.js"))]'):
        script.drop_tree()
    shell.find("head").append(E.link(rel="stylesheet", href="/manual.css"))
    shutil.copyfile(Path(__file__).with_name("manual.css"), site.output / "manual.css")
    shutil.copytree(wiki / "screenshots", site.output / "docs/screenshots")
    sidebar = render((wiki / "_Sidebar.md").read_text().split("\n---")[0])
    sidebar.tag = "aside"
    for h in sidebar.cssselect("h1"):
        h.tag = "h2"

    def write(path, article, modified, source, title=None, description=None, nav=None):
        doc = deepcopy(shell)
        panel = doc.cssselect("main")[0]
        panel.append(article)
        panel.append(deepcopy(sidebar if nav is None else nav))
        if title:
            for old in article.cssselect("h1"):
                old.tag = "h2"
            article.insert(0, E.h1(title))
        else:
            title = article.find(".//h1").text_content().strip()
        article.append(E.p(E.a("GitHub", href=source, **{"class": "abx-github"})))
        diagrams = article.cssselect(".language-mermaid, pre[lang=mermaid] > code")
        for code in diagrams:
            if path.startswith("/tools/abxpkg/"):
                code.text = deepwiki.diagram(code.text)
            code.getparent().set("class", "mermaid")
            code.getparent().attrib.pop("lang", None)
            code.drop_tag()
        if diagrams:
            article.append(E.script(src="https://cdn.jsdelivr.net/npm/mermaid@11.12.1/dist/mermaid.min.js", defer="defer"))
        site.write(
            doc,
            path,
            HOME + "/",
            modified,
            title=title if "ArchiveBox" in title else title + " · ArchiveBox",
            article=True,
            description=description,
        )

    def wiki_page(path, source, title=None, body=None):
        file = wiki / source
        article = render(body if body is not None else file.read_text())
        if not title and article.find(".//h1") is None:
            title = file.stem.replace("-", " ")
        if path == "/docs/":
            versions = E.p(
                E.a("Documentation", href="/docs/" + args.version + "/"), " · ", E.a("Developer Documentation", href="/docs/dev/")
            )
            article.insert(1, versions)
        if path == "/reference/configuration/":
            # Preserve legacy lowercase wiki IDs, and expose exact schema keys
            # next to their plugin links even when the wiki describes only Core.
            existing = set(article.xpath(".//@id"))
            links = E.ul()
            for key, plugins in sorted(site.keys.items()):
                if key not in existing:
                    links.append(E.li(E.a(E.code(key), href="/plugins/" + plugins[0] + "/#" + key, id=key)))
            article.append(links)
        write(path, article, wiki_date, "https://github.com/ArchiveBox/ArchiveBox/wiki/" + file.stem, title)

    for file in sorted(wiki.glob("*.md")):
        if file.stem.lower() in WIKI:
            wiki_page(WIKI[file.stem.lower()], file.name)
    for file in sorted((wiki / "compare").glob("*-vs-ArchiveBox.md")):
        wiki_page(WIKI[file.stem.lower()], "compare/" + file.name, file.stem.replace("-", " "))
    for route, source, title, part in [
        ("guide/legal-evidence", "OSINT-Preservation", "Legal evidence", "Verify the evidence"),
        ("guide/bookmark-archiving", "Quickstart", "Bookmark archiving", "2. Get your list"),
        ("guide/clone-a-site", "Usage", "Clone a site", "Import a single URL"),
        ("guide/team-research", "Setting-up-Authentication", "Team research", "Set Up Admin Web UI Permissions"),
        ("reference/rest-api", "Setting-up-Authentication", "REST API", "REST API"),
        ("reference/data-layout", "Usage", "Disk layout", "Disk Layout"),
    ]:
        text = (wiki / (source + ".md")).read_text()
        body = section(text, part)
        if route == "guide/bookmark-archiving":
            body += "\n" + section(text, "3. Add your URLs")
        if route == "guide/clone-a-site":
            body += "\n" + section((wiki / "Docker.md").read_text(), "Usage")
        if route == "guide/team-research":
            body += "\n" + section(text, "Registration, permissions, and linking")
        wiki_page("/" + route + "/", source + ".md", title, body)
    for route, part, title in [
        ("reference/input-sources", "Input Formats", "Input sources"),
        ("reference/output-types", "Output Formats", "Output types"),
        ("compare", "Comparison to Other Projects", "Comparison to Other Projects"),
    ]:
        write(
            "/" + route + "/",
            render(section(readme, part)),
            site.date,
            "https://github.com/ArchiveBox/ArchiveBox#" + part.lower().replace(" ", "-"),
            title,
        )

    # Existing repository material remains Markdown. Relative images point to
    # the revision used for the text, so changes upstream cannot break an export.
    def repository(repo, filename="README.md"):
        folder = args.readmes / repo
        revision = json.loads((folder / "revision.json").read_text())
        text = (folder / filename).read_text()
        article = render(text)
        for img in article.cssselect("img[src^='/docs/screenshots/']"):
            img.set("src", img.get("src")[6:])
        for node in article.xpath(".//a[@href] | .//img[@src]"):
            key = "href" if node.tag == "a" else "src"
            raw = node.get(key)
            if not raw.startswith(("#", "/")) and not urlsplit(raw).scheme:
                base = (
                    f"https://raw.githubusercontent.com/ArchiveBox/{repo}/{revision['sha']}/"
                    if key == "src"
                    else f"https://github.com/ArchiveBox/{repo}/blob/{revision['sha']}/"
                )
                node.set(key, urljoin(base, raw))
        return text, article, revision["date"], "https://github.com/ArchiveBox/" + repo

    for folder in sorted(args.readmes.iterdir()):
        if not (folder / "revision.json").is_file() or folder.name == "archivebox-browser-extension":
            continue
        repo = folder.name
        text, article, modified, source = repository(repo)
        nav = E.aside()
        if repo == "abxpkg":
            _, caching, _, _ = repository(repo, "docs/provider-caching.md")
            link = "/tools/abxpkg/provider-caching/"
            nav.append(E.p(E.a("abxpkg", href="/tools/abxpkg/")))
            nav.append(E.p(E.a("Provider caching", href=link)))
            nav.append(E.p(E.a("Providers", href="/tools/abxpkg/providers/")))
            nav.append(E.p(E.a("Playground", href="/tools/abxpkg/playground/")))
            nav.append(E.p(E.a("DeepWiki", href="https://deepwiki.com/ArchiveBox/abxpkg")))
            chapters = deepwiki.pages(folder / "deepwiki")
            paths = {}
            for key, (label, _) in chapters.items():
                slug = re.sub("[^a-z0-9]+", "-", label.lower()).strip("-")
                paths[key] = "/tools/abxpkg/" + slug + "/"
                item = E.a(label, href=paths[key])
                if "." in key:
                    nav[-1].append(E.li(item))
                else:
                    nav.extend([E.h2(item), E.ul()])
            revision = json.loads((folder / "revision.json").read_text())["sha"]
            for key, (_, markdown) in chapters.items():
                chapter = render(markdown)
                for a in chapter.cssselect("a[href]"):
                    href = a.get("href")
                    if href.startswith("#") and href[1:] in paths:
                        a.set("href", paths[href[1:]])
                    elif not href.startswith(("#", "/")) and not urlsplit(href).scheme:
                        # MCP encodes source citations as [file.py:10-15]().
                        filename, _, span = (href or a.text_content().strip()).partition(":")
                        lines = "#L" + span.replace("-", "-L") if span else ""
                        a.set("href", source + "/blob/" + revision + "/" + filename + lines)
                title = chapter.find(".//h1")
                title.text = title.text_content() + " · abxpkg"
                write(paths[key], chapter, modified, source, nav=nav)
            write(link, caching, modified, source + "/blob/main/docs/provider-caching.md", nav=nav)
        for heading in article.cssselect("h2[id],h3[id]"):
            nav.append(E.p(E.a(heading.text_content(), href="#" + heading.get("id"))))
        path = "/agent/readme/" if repo == "archivebox-chat-bot" else "/tools/" + repo + "/"
        write(path, article, modified, source, repo if repo in ("zfs", "abxpkg") else None, nav=nav)
    for name, file in (("mcp", "archivebox/mcp/README.md"), ("skill", "skills/archivebox/SKILL.md")):
        text = (args.archivebox / file).read_text()
        if text.startswith("---"):
            text = text.split("---", 2)[2]
        write(
            "/agent/" + name + "/",
            render(text),
            site.date,
            "https://github.com/ArchiveBox/ArchiveBox/blob/dev/" + file,
            "ArchiveBox Skill" if name == "skill" else None,
        )
    extension = "archivebox-browser-extension"
    _, privacy, modified, source = repository(extension, "PRIVACY.md")
    write("/apps/Extension/privacy/", privacy, modified, source + "/blob/main/PRIVACY.md")
    community = render((args.community / "README.md").read_text())
    community.insert(1, E.p(E.a("Community chat", href="https://zulip.archivebox.io/")))
    write("/community/", community, date(args.community), "https://github.com/ArchiveBox/community")
    # Mintlify tabs contain authored examples in multiple languages. Native
    # details preserve every example without executing third-party MDX.
    bus_date = date(args.abxbus)
    navigation = json.loads((args.abxbus / "docs/docs.json").read_text())["navigation"]
    nav = E.aside()
    for tab in navigation["tabs"]:
        for group in tab["groups"]:
            nav.append(E.h2(group["group"]))
            links = E.ul()
            for slug in group["pages"]:
                if not isinstance(slug, str):
                    continue
                filename = args.abxbus / "docs" / (slug + ".mdx")
                title = re.search(r"^title: *(.*)$", filename.read_text(), re.M)[1].strip('"')
                links.append(E.li(E.a(title, href="/tools/abxbus/" + (slug + "/" if slug != "index" else ""))))
            nav.append(links)
    for file in sorted((args.abxbus / "docs").rglob("*.mdx")):
        relative = file.relative_to(args.abxbus / "docs").with_suffix("").as_posix()
        path = "/tools/abxbus/" + ("" if relative == "index" else relative + "/")
        _, front, text = file.read_text().split("---", 2)
        props = dict(re.findall(r"^(title|description): *(.*)$", front, re.M))
        text = re.sub(r"</?Tabs>", "", text)
        text = re.sub(r'<Tab title="([^"]+)">', r"<details open><summary>\1</summary>\n\n", text).replace(
            "</Tab>", "\n\n</details>"
        )
        article = render(text)
        for a in article.cssselect("a[href]"):
            raw = a.get("href")
            if not raw.startswith("#") and not urlsplit(raw).scheme:
                a.set("href", urljoin("https://abxbus.archivebox.io/" + relative, raw))
        write(
            path,
            article,
            bus_date,
            "https://github.com/ArchiveBox/abxbus/blob/main/docs/" + relative + ".mdx",
            props["title"].strip('"') + " · abxbus",
            props.get("description"),
            nav=nav,
        )
    for group, title in [("guide", "Guides"), ("reference", "Reference"), ("apps", "Apps"), ("tools", "Tools")]:
        links = E.ul()
        for path in sorted(site.pages):
            if re.fullmatch("/" + group + "/[^/]+/", path):
                page = html.fromstring((site.output / path.strip("/") / "index.html").read_text())
                links.append(E.li(E.a(page.find(".//title").text.split(" · ")[0], href=path)))
        write("/" + group + "/", E.article(links), wiki_date, "https://github.com/ArchiveBox/ArchiveBox/wiki", title)
