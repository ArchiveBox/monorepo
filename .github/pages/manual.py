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
from markdown import REST_API, publish_skill

ROUTES = {
    "home": "/docs/",
    "screenshots": "/screenshots/",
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
    "sharing-and-permissions": "/reference/sharing-and-permissions/",
    "archivebox-query-language": "/reference/archivebox-query-language/",
    "archivebox-plugin-specification": "/reference/archivebox-plugin-specification/",
    "ingress-https-and-dns": "/reference/ingress-https-and-dns/",
    "usage": "/reference/usage/",
    "archivebox-architecture-diagrams": "/reference/architecture/",
    "web-archiving-community": "/community/",
    "integrating-with-slack": "/agent/chat-bots/",
}
HOME = "https://archivebox.io"
WIKI = {}


def wiki_url(name, fragment=""):
    key = unquote(name.removeprefix("./")).lower().removesuffix(".md").replace(" ", "-") or "home"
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
            ("setting-up-search", "ripgrep"): "/guide/search-setup/#results-ranking-and-limits",
            ("configuration", "ldap"): "/reference/configuration/#ldap-settings",
            ("configuration", "puid--pgid"): "/docs/dev/Configuration/#puid-pgid",
            ("configuration", "custom_templates_dir"): "/docs/dev/Configuration/#custom-templates-dir",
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
    return path + ("#" + fragment if fragment else "") if path else None


def page_key(file):
    # A filename becomes a single URL segment. Keep query and fragment
    # delimiters out of generated paths, including dot-only filenames.
    return re.sub(r"[?#%\\]+", "-", file.stem.lower().replace(" ", "-")).strip(".") or "-"


def register(wiki):
    # An old spelling can point at a section, but an actual page with
    # that name owns its own URL. Only advertise pages in this revision.
    WIKI.clear()
    WIKI["screenshots"] = ROUTES["screenshots"]
    WIKI["personas"] = "/reference/cli/#import-browser-cookies-into-a-persona"
    for path in sorted(wiki.glob("*.md")):
        if not path.name.startswith("_") and path.name.lower() != "readme.md":
            key = page_key(path)
            WIKI[key] = ROUTES.get(key, "/guide/" + key + "/")
    for path in (wiki / "compare").glob("*-vs-ArchiveBox.md"):
        WIKI[path.stem.lower()] = "/compare/" + path.stem + "/"


def take_section(article, key):
    # Only split top-level headings. A matching anchor inside a list,
    # example or table must never move the rest of that container.
    heading = article.find(f"./*[@id='{key}']")
    if heading is None or heading.tag not in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return []
    nodes = [heading]
    for sibling in heading.itersiblings():
        if sibling.tag in ("h1", "h2", "h3", "h4", "h5", "h6") and sibling.tag <= heading.tag:
            break
        nodes.append(sibling)
    return nodes


def prepare_guides(wiki):
    register(wiki)
    articles = {
        page_key(file): (file, render(file.read_text()))
        for file in sorted(wiki.glob("*.md"))
        if page_key(file) in WIKI and page_key(file) != "screenshots"
    }
    redirects = {}
    aliases = {}
    moved = {}
    # One copy of each section. Leave a link in the original flow, and track
    # every child heading as well as the parent for incoming bookmarks.
    for source, key, dest, title in [
        ("quickstart", "2-get-your-list-of-urls-to-archive", "/reference/input-sources/", "Input sources"),
        ("osint-preservation", "verify-the-evidence", "/guide/legal-evidence/", "Legal evidence"),
        ("usage", "import-list-of-links-from-browser-history", "/guide/bookmark-archiving/", "Bookmark archiving"),
        ("usage", "import-a-single-url", "/guide/clone-a-site/", "Clone a site"),
        ("usage", "disk-layout", "/reference/data-layout/", None),
        ("usage", "cli-usage", "/reference/cli/", None),
        ("usage", "ui-usage", "/reference/web-ui/", None),
        ("usage", "python-shell-usage", "/reference/python-shell/", None),
        ("usage", "sql-shell-usage", "/reference/sql-shell/", None),
        ("usage", "python-api-usage", "/reference/python-api/", None),
        ("chromium-install", "setting-up-a-chromium-user-profile", "/guide/cookies-and-sessions/", None),
        ("setting-up-authentication", "set-up-admin-web-ui-permissions", "/guide/team-research/", "Team research"),
        ("setting-up-authentication", "registration-permissions-and-linking", "/guide/team-research/", "Team research"),
        ("setting-up-authentication", "rest-api", REST_API, None),
    ]:
        if source not in articles or dest in WIKI.values():
            continue
        file, article = articles[source]
        nodes = take_section(article, key)
        if not nodes:
            # Preserve bookmarks to a former split page when its heading
            # changes. Leave all the prose in the source document.
            aliases[dest] = WIKI[source]
            continue
        heading = nodes[0]
        label = heading.text_content()
        parent = redirects.setdefault(WIKI[source], {})
        for node in nodes:
            for anchor in node.xpath("descendant-or-self::*/@id"):
                # The CLI section contains links to the two import guides we
                # already extracted. Both paths must reach those guides directly.
                if anchor in parent:
                    redirects.setdefault(dest, {})[anchor] = parent[anchor]
                else:
                    parent[anchor] = dest + "#" + anchor
        # Sidebar links should go to the top of the relevant page. Existing
        # bookmarks still land on the precise section within it.
        heading.addprevious(E(max(heading.tag, "h2"), E.a(label, href=dest if dest not in moved else parent[key]), id=key))
        if source == "quickstart" and heading.text:
            heading.text = heading.text.removeprefix("2. ")
        if title is None:
            # The section heading becomes the page title, retaining its ID.
            heading.tag = "h1"
        elif heading.tag in ("h3", "h4"):
            heading.tag = "h2"
        target = moved.setdefault(dest, (file, title, html.Element("article")))[2]
        target.extend(nodes)
    if "usage" in articles:
        usage = articles["usage"][1]
        routes = redirects.setdefault(WIKI["usage"], {})
        extension = take_section(usage, "browser-extension-usage")
        if extension:
            routes["browser-extension-usage"] = "/apps/Extension/#setup"
            routes["more-info"] = "/apps/Extension/#alternative-extensions-for-archiving"
            extension[0].addprevious(
                E.h2(E.a(extension[0].text_content(), href="/apps/Extension/"), id="browser-extension-usage")
            )
            for node in extension:
                node.drop_tree()
        # Deduplicate only the links we actually moved and only when
        # there is a table of contents. Preserve unrelated list entries.
        for toc in usage.findall("ul"):
            links = [a for a in toc.cssselect("a[href^='#']") if a.get("href")[1:].lower() in routes]
            if not links:
                continue
            for link in links:
                key = link.get("href")[1:].lower()
                link.set("id", key)
                link.set("href", routes[key].partition("#")[0])
                if key == "browser-extension-usage":
                    link.tail = None
            for heading in usage.findall("h2"):
                key = heading.get("id")
                if key in routes and heading.find("a") is not None:
                    if not toc.xpath(".//*[@id=$key]", key=key):
                        toc.append(E.li(heading.find("a"), id=key))
                    heading.drop_tree()
            break
    if "/guide/clone-a-site/" in moved and "docker" in articles:
        moved["/guide/clone-a-site/"][2].append(E.p(E.a("Docker Compose", href=WIKI["docker"] + "#usage")))
    if "/guide/bookmark-archiving/" in moved:
        moved["/guide/bookmark-archiving/"][2].insert(0, E.p(E.a("Supported Sources", href="/reference/input-sources/")))
    for path in moved:
        aliases.pop(path, None)
    return articles, moved, redirects, aliases


def merge_exports(article, exports):
    # Both the README and Quickstart list browser and service export links.
    # Keep Quickstart's descriptive labels, adding only sources it omits.
    listing = exports.find("ul")
    if listing is None:
        article.extend(exports)
        return
    names = {a.text_content().removesuffix(" Bookmarks").removesuffix(" Posts") for a in listing.cssselect("a")}
    for instructions in article.cssselect("li i"):
        if not instructions.text_content().startswith("Instructions:"):
            continue
        for link in instructions.cssselect("a"):
            name = link.text_content()
            if name == "IE":
                name = "Internet Explorer"
            if name not in names and name != "and more...":
                listing.append(E.li(link))
                link.tail = None
                names.add(name)
        instructions.drop_tree()
    article.extend(exports)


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
    for paragraph in article.cssselect("blockquote > p:first-child"):
        alert = re.match(r"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*", paragraph.text or "")
        if alert:
            label = E.strong(alert[1].title())
            label.tail = paragraph.text[alert.end() :]
            paragraph.text = None
            paragraph.insert(0, label)
            paragraph.getparent().classes.add("alert")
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
    # Invalid URLs (e.g. an incomplete IPv6 address) can survive
    # Markdown sanitization but fail parsing during site-wide rewriting.
    for node in article.xpath(".//a[@href] | .//img[@src]"):
        attr = "href" if node.tag == "a" else "src"
        try:
            urlsplit(node.get(attr))
        except ValueError:
            print(f"::warning::Invalid Markdown URL: {node.get(attr)!r}")
            del node.attrib[attr]
    for link in article.cssselect("a[href]"):
        raw = link.get("href")
        name, _, fragment = raw.partition("#")
        if name and (path := wiki_url(name, fragment)):
            link.set("href", HOME + path)
    return article


def documents(site, args):
    def date(directory):
        return subprocess.check_output(["git", "log", "-1", "--format=%cI"], cwd=directory, text=True).strip()

    wiki = args.wiki
    wiki_date = date(wiki)
    readme = render((args.archivebox / "README.md").read_text())
    # Read this before splitting the README into sections. Both readers and
    # the API catalog should be sent to the same public server.
    demos = {url.rstrip("/") for url in readme.xpath('//a[normalize-space()="Demo"]/@href')}
    if len(demos) != 1:
        raise ValueError(f"Expected a single ArchiveBox demo server in README.md, found {demos}")
    site.demo = demos.pop()

    # Keep the examples linked by the wiki with the feature they describe.
    # Taking only the relevant details avoids copying the whole README.
    def find_article(key):
        if key in site.articles:
            return site.articles[key][1]
        if key in site.moved:
            return site.moved[key][2]
        return None

    usage = find_article("usage")
    cli = find_article("/reference/cli/")
    install = find_article("install")
    web_ui = find_article("/reference/web-ui/")
    for details in readme.xpath("./details[summary]"):
        label = details.find("summary").text_content()
        if "SQL/Python/Filesystem Usage" in label and usage is not None:
            details.set("id", "sqlpythonfilesystem-usage")
            if (toc := usage.find("ul")) is not None:
                toc.addnext(details)
            else:
                usage.append(details)
        elif "TrueNAS / UNRAID" in label and install is not None:
            details.set("id", "other-options")
            for link in details.cssselect("a[href='#cli-usage']"):
                link.set("href", "/reference/cli/")
                link.text = "CLI Usage"
            if (option := install.get_element_by_id("option-b-uv-install-shortcut", None)) is not None:
                option.addprevious(details)
            else:
                install.append(details)
        elif "CLI Usage Examples:" in label and cli is not None:
            details.set("id", "cli-usage-examples")
            cli.append(details)
            for link in cli.xpath('.//a[.="README: Usage"]'):
                link.set("href", "#cli-usage-examples")
    if web_ui is not None:
        web_ui.extend(take_section(readme, "saving-multiple-snapshots-of-a-single-url"))
    shell = deepcopy(site.template)
    main = shell.cssselect("main")[0]
    main.clear()
    main.set("class", "manual")
    main.set("id", "manual")
    for script in shell.xpath('//script[not(contains(@src,"chrome.js"))]'):
        script.drop_tree()
    shell.find("head").append(
        E.link(
            rel="stylesheet",
            href="https://cdn.jsdelivr.net/npm/github-markdown-css@5.9.0/github-markdown.css",
            integrity="sha384-X2shx+NJpjDz2Pj4RRV7UUJWOF5zvFlJ8H8hzDTDEK8HIYY31T157AgGG6Kjq4w0",
            crossorigin="anonymous",
        )
    )
    shell.find("head").append(E.link(rel="stylesheet", href="/manual.css"))
    shutil.copyfile(Path(__file__).with_name("manual.css"), site.output / "manual.css")
    for folder in ("screenshots", "images"):
        if (wiki / folder).is_dir():
            shutil.copytree(wiki / folder, site.output / "docs" / folder)
    sidebar_file = wiki / "_Sidebar.md"
    sidebar = render(sidebar_file.read_text()) if sidebar_file.is_file() else html.Element("aside")
    # A divider between topics is part of the navigation. Only omit
    # the wiki footer when the divider precedes the final badge block.
    for divider in sidebar.findall("hr"):
        tail = list(divider.itersiblings())
        if tail and all(node.tag == "p" and node.xpath(".//img") and not node.text_content().strip() for node in tail):
            for node in [divider, *tail]:
                node.drop_tree()
            break
    if not sidebar.cssselect("a[href]"):
        sidebar.append(
            E.ul(*(E.li(E.a(file.stem.replace("-", " "), href=WIKI[key])) for key, (file, _) in site.articles.items()))
        )
    sidebar.tag = "aside"
    for heading in sidebar.cssselect("h1, h2"):
        heading.tag = "h2" if heading.tag == "h1" else "h3"
    # The site header already displays the logo. Keep the wiki's home link.
    for home in sidebar.xpath(".//a[@href=$url and img and not(normalize-space())]", url=HOME + "/docs/"):
        home.remove(home.find("img"))
        home.append(E.span({"aria-hidden": "true"}, "📖"))
        home[-1].tail = " Documentation"
    # Wiki entries use different emoji widths, and some have no space
    # before the first link. Keep the symbol separate from the link text
    # so wrapped labels and notes can share the same left edge.
    for item in sidebar.cssselect("li"):
        icon = (item.text or "").strip()
        if icon and not any(char.isalnum() for char in icon):
            item.text = None
            item.insert(0, E.span({"aria-hidden": "true"}, icon))
            item[0].tail = " "
    # Link to the local instructions by source URL so wiki editors can
    # rename links without changing where they lead.
    for link in sidebar.cssselect("a[href]"):
        destination = {
            "https://github.com/ArchiveBox/ArchiveBox/pull/1418": "/reference/webhooks/",
            HOME + "/docs/dev/apidocs/": "/reference/python-api/" if "/reference/python-api/" in site.moved else None,
            "https://github.com/ArchiveBox/archivebox-chat-bot": WIKI.get("integrating-with-slack"),
        }.get(link.get("href"))
        if destination:
            link.set("href", destination)
    site.sidebar = sidebar

    def write(path, article, modified, source, title=None, description=None, nav=None):
        doc = deepcopy(shell)
        panel = doc.cssselect("main")[0]
        # Generated reference pages also pass plain etree elements here.
        article.set("class", (article.get("class", "") + " markdown-body").strip())
        panel.append(article)
        # Long commands or URLs in adjacent columns can squeeze prose to
        # one word per line. Keep short labels and icon columns compact.
        for cell in article.iter("td"):
            if len(cell.text_content().split()) >= 5:
                cell.classes.add("prose")
        aside = deepcopy(sidebar if nav is None else nav)
        # A sidebar heading like Usage must not shadow a real article anchor.
        for heading in aside.xpath(".//*[@id]"):
            del heading.attrib["id"]
        menu = E.details(E.summary("Documentation"), open="")
        menu.extend(list(aside))
        aside.append(menu)
        panel.insert(0, aside)
        panel.append(
            E.script("""
            const menu = document.querySelector("main.manual aside > details");
            const mobile = matchMedia("(max-width:850px)");
            function showMenu() {
                menu.open = !mobile.matches;
                // Reveal the current topic without moving the article away from a URL fragment.
                const current = menu.querySelector('[aria-current="page"]');
                const sidebar = menu.parentElement;
                if (menu.open && current) {
                    const rect = current.getBoundingClientRect();
                    const y = rect.top - sidebar.getBoundingClientRect().top;
                    if (y < 0 || y > sidebar.clientHeight - 48) sidebar.scrollTop += y + (rect.height - sidebar.clientHeight) / 2;
                }
            }
            mobile.addEventListener("change", showMenu);
            showMenu();
        """)
        )
        if title:
            for old in article.cssselect("h1"):
                old.tag = "h2"
            article.insert(0, E.h1(title))
        else:
            heading = article.find(".//h1")
            title = heading.text_content().strip() if heading is not None else path.strip("/").split("/")[-1].replace("-", " ")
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

    def wiki_page(path, file, article, title=None):
        # Full-size links and thumbnails share the same paths relative to the wiki root.
        for node in article.cssselect("a[href], img[src]"):
            key = "href" if node.tag == "a" else "src"
            path_in_docs = node.get(key).removeprefix("./")
            if path_in_docs.startswith(("screenshots/", "images/")):
                node.set(key, "/docs/" + path_in_docs)
        if not title and article.find(".//h1") is None:
            title = file.stem.replace("-", " ")
        if path == "/docs/":
            # "Expand Pages" is a GitHub wiki control.
            for note in article.xpath('./p[contains(., "Use the sidebar on the right") or contains(., "Expand the ")]'):
                note.drop_tree()
            versions = E.p(
                E.a("Documentation", href="/docs/" + args.version + "/"), " · ", E.a("Developer Documentation", href="/docs/dev/")
            )
            article.insert(1, versions)
        if path == "/community/" and (heading := article.get_element_by_id("from-webrecorder", None)) is not None:
            heading.addprevious(E.span(id="from-the-webrecorderio-team-and-the-rhizomeorgconifer-team"))
        if path == "/reference/configuration/":
            # Preserve legacy lowercase wiki IDs, and expose exact schema keys
            # next to their plugin links even when the wiki describes only Core.
            existing = set(article.xpath(".//@id"))
            legacy = {a.get("id"): a for a in article.xpath(".//a[@id and not(node())]")}

            # Legacy wiki settings headings use the display name (e.g. yt-dlp).
            # Resolve against the actual catalog instead of maintaining a slug list.
            def normalize(label):
                return re.sub("[^a-z0-9]", "", label.lower())

            names = {normalize(label): name for name, config in site.plugins.items() for label in (name, config["title"])}
            for anchor in legacy:
                if anchor.endswith("-settings") and (name := names.get(normalize(anchor.removesuffix("-settings")))):
                    site.redirects.setdefault(path, {})[anchor] = f"/plugins/{name}/#configuration"
            links = E.ul({"class": "plugin-keys"})
            for key, plugins in sorted(site.keys.items()):
                if key not in existing:
                    link = E.a(E.code(key), href="/plugins/" + plugins[0] + "/#" + key, id=key)
                    # Empty lowercase wiki anchors used to land above a long
                    # list. Put each legacy bookmark beside the matching key.
                    item = E.li(link)
                    if key.lower() in legacy:
                        legacy[key.lower()].drop_tree()
                        item.set("id", key.lower())
                    links.append(item)
            heading = article.get_element_by_id("plugin-configuration", None)
            article.append(E.details(E.summary(heading.text_content() if heading is not None else "Plugin configuration"), links))
        write(path, article, wiki_date, "https://github.com/ArchiveBox/ArchiveBox/wiki/" + file.stem, title)

    # Keep the action in the Rules list but move its HTTP example to Webhooks.
    webhooks = E.article()
    links = E.ul()
    rules = find_article("rules-engine")
    if rules is not None:
        for request in rules.xpath('.//li[strong="Send HTTP request"]')[:1]:
            request.addprevious(E.li(E.a(request.find("strong").text_content(), href="/reference/webhooks/")))
            request.tag = "p"
            request.set("id", "send-http-request")
            webhooks.append(request)
        links.append(E.li(E.a("Rules Engine", href=WIKI["rules-engine"] + "#what-does-each-action-receive")))
    links.append(E.li(E.a("UI Screenshots", href="/screenshots/#rule-actions")))
    sheets = find_article("archiving-urls-from-google-sheets")
    if sheets is not None:
        for example in sheets.xpath('.//*[starts-with(local-name(), "h") and contains(@id, "webhooks")]')[:1]:
            links.append(
                E.li(E.a(example.text_content(), href=WIKI["archiving-urls-from-google-sheets"] + "#" + example.get("id")))
            )
    links.append(E.li(E.a("Python API", href="/docs/dev/apidocs/archivebox/archivebox.api.webhooks/")))
    webhooks.append(links)
    write(
        "/reference/webhooks/",
        webhooks,
        wiki_date,
        "https://github.com/ArchiveBox/ArchiveBox/blob/dev/archivebox/api/webhooks.py",
        "Webhooks",
    )
    if "home" not in site.articles:
        index = deepcopy(sidebar)
        index.tag = "article"
        write("/docs/", index, wiki_date, "https://github.com/ArchiveBox/ArchiveBox/wiki", "Documentation")
    for key, (file, article) in site.articles.items():
        wiki_page(WIKI[key], file, article)
    for file in sorted((wiki / "compare").glob("*-vs-ArchiveBox.md")):
        wiki_page(WIKI[file.stem.lower()], file, render(file.read_text()), file.stem.replace("-", " "))
    for path, (file, title, article) in site.moved.items():
        if path != "/reference/input-sources/":
            wiki_page(path, file, article, title)
    for path, key, fragment, title in [
        (
            "/reference/input-sources/",
            "input-formats-how-to-pass-urls-into-archivebox-for-saving",
            "input-formats",
            "Input sources",
        ),
        ("/reference/output-types/", "output-formats-what-archivebox-saves-for-each-url", "output-formats", "Output types"),
        ("/compare/", "comparison-to-other-projects", "comparison-to-other-projects", "Comparison to Other Projects"),
        ("/reference/dependencies/", "dependencies", "dependencies", "Dependencies"),
        ("/guide/development/", "archivebox-development", "archivebox-development", "ArchiveBox Development"),
    ]:
        if path in site.pages:
            continue
        article = html.Element("article")
        for node in take_section(readme, key)[1:]:
            if node.get("id") == "further-reading":
                break
            article.append(node)
        # Adjacent README sections use empty named anchors before headings.
        # They belong with the destination rather than the preceding section.
        for anchor in article.xpath("./a[@name and not(node())]"):
            anchor.drop_tree()
        article.set("id", fragment)
        if path == "/reference/input-sources/" and path in site.moved:
            merge_exports(article, site.moved[path][2])
        for details in article.cssselect("details"):
            details.set("open", "")
        write(path, article, site.date, "https://github.com/ArchiveBox/ArchiveBox#" + fragment, title)

    # Existing repository material remains Markdown. Relative images point to
    # the revision used for the text, so changes upstream cannot break an export.
    def repository(repo, filename="README.md"):
        folder = args.readmes / repo
        revision = json.loads((folder / "revision.json").read_text())
        text = (folder / filename).read_text()
        article = render(text)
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
        source = args.archivebox / file
        if name == "skill":
            # Render the body of the exact bytes published for installation.
            # Keep original links for verification before the wiki can repair
            # stale URLs. Human readers should open the corresponding HTML.
            article = render(publish_skill(source, site.output))
            for link in article.cssselect("a[href]"):
                href = link.get("href")
                if href.startswith(HOME + "/"):
                    site.skill_links.add(href)
                    if href.endswith("/index.md"):
                        link.set("href", href.removesuffix("index.md"))
        else:
            article = render(source.read_text())
        write(
            "/agent/" + name + "/",
            article,
            site.date,
            "https://github.com/ArchiveBox/ArchiveBox/blob/dev/" + file,
            "ArchiveBox Skill" if name == "skill" else None,
        )
    extension = "archivebox-browser-extension"
    _, privacy, modified, source = repository(extension, "PRIVACY.md")
    write("/apps/Extension/privacy/", privacy, modified, source + "/blob/main/PRIVACY.md")
    # Mintlify tabs contain authored examples in multiple languages. Native
    # details preserve every example without executing third-party MDX.
    bus_date = date(args.abxbus)
    navigation = json.loads((args.abxbus / "docs/docs.json").read_text())["navigation"]
    nav = E.aside()
    # Mintlify nests integrations under groups. Keep their pages reachable
    # from the same sidebar as the top-level guides.
    def add_groups(groups):
        for group in groups:
            nav.append(E.h2(group["group"]))
            links = E.ul()
            for slug in group["pages"]:
                if isinstance(slug, dict):
                    add_groups([slug])
                    continue
                filename = args.abxbus / "docs" / (slug + ".mdx")
                title = re.search(r"^title: *(.*)$", filename.read_text(), re.M)[1].strip('"')
                links.append(E.li(E.a(title, href="/tools/abxbus/" + (slug + "/" if slug != "index" else ""))))
            if len(links):
                nav.append(links)

    for tab in navigation["tabs"]:
        add_groups(tab["groups"])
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
            (relative.split("/")[-1].title() if relative.startswith("integrations/") and props["title"] == "Overview" else props["title"].strip('"')) + " · abxbus",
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
