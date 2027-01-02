# /// script
# requires-python = ">=3.13"
# dependencies = ["lxml>=6,<7", "cssselect>=1.3,<2", "cmarkgfm>=2024", "nh3>=0.3,<0.4", "html5lib==1.1", "pillow>=11,<13", "html-to-markdown==4.3.0", "pyyaml>=6,<7"]
# ///
"""Assemble archivebox.io from verified static sites and the synchronized wiki."""

import argparse
import json
import re
import shutil
import subprocess
from copy import deepcopy

from pathlib import Path
from urllib.parse import urljoin, urlsplit, unquote
from xml.etree import ElementTree as ET

from html5lib.constants import adjustSVGAttributes
from lxml import html
from lxml.builder import E
from markdown import AI_CATALOG, API_CATALOG, REST_API, SKILL, publish_markdown
from metadata import DESCRIPTIONS, TITLES, crosslink, documentation_topic, page_title, social_image, verify_metadata

from sources import SITES
from screenshots import captions, EXTENSION
from manual import documents, prepare_guides, wiki_url
from plugins import contributions, plugin_commands, plugin_metadata, plugin_modules, resources, screenshots, render_screenshots, verify_plugin_metadata

HOME = "https://archivebox.io"
SEARCH = "/docs/dev/search/"
SEARCH_DESCRIPTION = "Search the ArchiveBox documentation in English."
HOSTS = {host + ".archivebox.io": prefix for host, (_, prefix) in SITES.items()}
HOSTS.update(
    {
        "linux.archivebox.io": "/apps/Electron/",
        "abxbus.archivebox.io": "/tools/abxbus/",
        "community.archivebox.io": "/community/",
        "archivebox.io": "/",
    }
)
# Both the wiki and the original README link to these topics in several forms.
README_LINKS = {
    "input-formats": "/reference/input-sources/",
    "output-formats": "/reference/output-types/",
    "archive-layout": "/reference/data-layout/",
    "screenshots": "/screenshots/",
    "dependencies": "/reference/dependencies/",
    "archivebox-development": "/guide/development/",
    "background--motivation": "/background/",
    "comparison-to-other-projects": "/compare/",
    "quickstart": "/install/",
    "cli-usage": "/reference/cli/",
    "sqlpythonfilesystem-usage": "/reference/usage/#sqlpythonfilesystem-usage",
    "other-options": "/guide/install/#other-options",
    "next-steps": "/guide/quickstart/#3-add-your-urls-to-the-archive",
    "saving-multiple-snapshots-of-a-single-url": "/reference/web-ui/#saving-multiple-snapshots-of-a-single-url",
    "easy-setup": "/install/",
    "package-manager-setup": "/guide/install/#option-c-bare-metal-setup",
    "static-archive-exporting": "/guide/publishing-your-archive/",
    "storage-requirements": "/reference/data-layout/#large-archives",
    "contributing-a-new-extractor": "/guide/development/#contributing-a-new-extractor",
}
INSTALL = {"compose": "docker", "uv": "pip", "brew": "brew", "apt": "apt", "hosting": "hosted"}
SECTIONS = {
    "features": "Features",
    "use-cases": "Use cases",
    "install": "Get ArchiveBox",
    "configuration": "Configuration",
    "inputs-and-outputs": "Inputs and outputs",
    "layout-security": "Layout & security",
    "background": "Background",
}
BROWSERS = {
    "chrome": "chrome.google.com",
    "brave": "chrome.google.com",
    "edge": "microsoftedge.microsoft.com",
    "firefox": "addons.mozilla.org",
    "safari": "app.archivebox.io",
}
# Only navigation labels are new. Each product's translated source supplies
# the body, setup instructions and headings, regardless of section order.
LABELS = {
    "en": "Features|Use cases|Configuration|Inputs and outputs|Layout & security|Background|Guides|Reference|Apps|Tools|Comparison to Other Projects|Documentation|Community|Privacy|Support|Source code|Give these docs to your AI Agents:",
    "es": "Funciones|Casos de uso|Configuración|Entradas y salidas|Estructura y seguridad|Contexto|Guías|Referencia|Aplicaciones|Herramientas|Comparación con otros proyectos|Documentación|Comunidad|Privacidad|Soporte|Código fuente|Comparte esta documentación con tus agentes de IA:",
    "fr": "Fonctionnalités|Cas d’utilisation|Configuration|Entrées et sorties|Structure et sécurité|Contexte|Guides|Référence|Applications|Outils|Comparaison avec d’autres projets|Documentation|Communauté|Confidentialité|Assistance|Code source|Partagez cette documentation avec vos agents IA :",
    "zh": "功能|使用场景|配置|输入和输出|布局与安全|背景|指南|参考|应用|工具|与其他项目比较|文档|社区|隐私|支持|源代码|将此文档分享给你的 AI 智能体：",
    "ru": "Возможности|Сценарии использования|Настройка|Входные и выходные данные|Структура и безопасность|История|Руководства|Справочник|Приложения|Инструменты|Сравнение с другими проектами|Документация|Сообщество|Конфиденциальность|Поддержка|Исходный код|Передайте эту документацию своим ИИ-агентам:",
    "ar": "الميزات|حالات الاستخدام|الإعدادات|المدخلات والمخرجات|البنية والأمان|الخلفية|الأدلة|المرجع|التطبيقات|الأدوات|المقارنة بمشاريع أخرى|الوثائق|المجتمع|الخصوصية|الدعم|الشفرة المصدرية|شارك هذه الوثائق مع وكلاء الذكاء الاصطناعي لديك:",
}
LABELS = {lang: dict(zip(LABELS["en"].split("|"), labels.split("|"), strict=True)) for lang, labels in LABELS.items()}

HERE = Path(__file__).parent
# lxml's HTML parser folds names to lowercase, including case-sensitive SVG icons.
SVG = {**adjustSVGAttributes, "lineargradient": "linearGradient", "radialgradient": "radialGradient", "clippath": "clipPath"}
SVG_NAME = re.compile(r"(?<=[< /])(" + "|".join(SVG) + r")(?=[=> ])")


def content(node):
    return " ".join("".join(node.itertext()).split())


def parse(path):
    return html.document_fromstring(path.read_text(), parser=html.HTMLParser(huge_tree=True))


def meta(doc, key):
    values = doc.xpath("//meta[@name=$key or @property=$key]/@content", key=key)
    return values[0] if values else ""


def shorten(text):
    text = " ".join(text.split())
    if len(text) <= 170:
        return text
    return (text[:167].rsplit(" ", 1)[0] if " " in text[120:167] else text[:167]) + "…"


def describe(root, fallback):
    for node in [*root.cssselect("p"), *root.cssselect("li")]:
        if node.xpath("ancestor::details | ancestor::*[contains(@class,'admonition')]"):
            continue
        text = content(node)
        # A section label or call to action can be longer than the intro in
        # some translations. Only use the paragraph that describes the topic.
        if "eyebrow" in node.get("class", "").split() or (len(node) == 1 and node[0].tag == "a" and content(node[0]) == text):
            continue
        if len(text) > 35:
            return text
    return fallback


def search_tool(form, description):
    # A single GET form works for keyboard users and WebMCP clients without
    # loading Sphinx's full search index on every page.
    form.set("toolname", "search")
    form.set("toolautosubmit", "")
    form.set("tooldescription", description)
    form.find('.//input[@name="q"]').set("toolparamdescription", "Search terms")


def sphinx_page(doc, prefix, path):
    title = content(doc.find("head/title"))
    name, _, edition = title.partition(" — ")
    # Preserve the edition, but put the module or topic before the common
    # package name so different manual tabs remain distinguishable.
    topic = documentation_topic(name.removeprefix("archivebox."))
    if path == prefix:
        topic = "Documentation"
    elif path == prefix + "Home/":
        topic = "Documentation home"
    elif path == prefix + "README/":
        topic = "README"
    version = edition.removeprefix("ArchiveBox ").removesuffix(" documentation")
    if path.startswith(prefix + "apidocs/archivebox/"):
        topic = "Python package" if name == "archivebox" else topic + " · Python API"
    title = f"{topic} · {version}"
    article = doc.cssselect('[itemprop="articleBody"]')[0]
    # Keep the versioned manuals on their own search indexes.
    for form in doc.xpath('//form[@id="rtd-search-form"]'):
        search_tool(form, f"Search the {edition}.")
    links = E.nav({"aria-label": "Documentation"})
    for slug, label in (("search", "Search"), ("genindex", "Index"), ("py-modindex", "Python Module Index")):
        if len(links):
            links[-1].tail = " · "
        links.append(E.a(label, href=HOME + prefix + slug + "/"))
    doc.find(".//footer/hr").addnext(links)

    # Sphinx concatenates standalone Markdown sections. Preserve the anchors
    # and relative depth of headings when they share a single page.
    headings = article.xpath(".//h1|.//h2|.//h3|.//h4|.//h5")
    top = article.findall(".//h1")
    if len(top) > 1:
        for heading in headings[headings.index(top[1]):]:
            heading.tag = "h" + str(int(heading.tag[1]) + 1)
    if path == prefix + "search/":
        article.insert(0, E.h1(name))
        return title, f"Search the {edition} for setup instructions, configuration options, and Python API reference pages."
    if path == prefix + "README/":
        return title, f"Explore the {edition} for an overview of web archiving features, installation options, and the ArchiveBox project."
    if path == prefix + "genindex/":
        return title, f"Find classes, methods, functions, and settings by name in the alphabetical index of the {edition}."
    if path == prefix + "py-modindex/":
        return title, f"Browse all Python packages and modules in the {edition} and open their API reference pages."
    if path.startswith(prefix + "apidocs/"):
        # The first paragraph is often an inherited class signature. Use
        # the module's own summary and exported names instead.
        summary = article.xpath(".//section[h1]/p[1]")
        members = [content(cell) for cell in article.cssselect("table.autosummary td:first-child")[:6]]
        detail = content(summary[0]) if summary else ""
        if members:
            detail += " Includes " + ", ".join(members) + "."
        return title, f"{edition}. Python API reference for {name}. " + detail
    summary = describe(article, "")
    return title, f"{name} · {edition}. {summary}"


def revision_date(directory):
    return subprocess.check_output(["git", "log", "-1", "--format=%cI"], cwd=directory, text=True).strip()


def language_path(language, path):
    return path if language == "en" else "/" + language + path


class Site:
    def __init__(self, core, inputs, output, date, plugin_root, sphinx):
        self.output = output
        self.sphinx = sphinx
        self.date = date
        self.pages = {}
        self.markdown_paths = {}
        self.skill_links = set()
        self.anchors = {}
        self.wiki_refs = {}
        self.keys = {}
        self.plugin_root = plugin_root
        self.plugin_revision = json.loads((inputs / "abx-plugins/build.json").read_text())["revision"]
        self.template = parse(core / "index.html")
        self.apps = self.template.cssselect(".abx-apps")[0]
        self.languages = {}
        self.plugins = {}
        for file in sorted(plugin_root.glob("*/config.json")):
            config = json.loads(file.read_text())
            if not config.get("hidden"):
                self.plugins[file.parent.name] = config
        self.platforms = {c.get("id") for c in parse(inputs / "archivebox-chat-bot/index.html").cssselect(".install-panel[id]")}
        for directory, prefix in [(core, "/"), *((inputs / repo, prefix) for repo, prefix in SITES.values())]:
            # Discover translations from real sibling HTML, never advertise an English fallback as a translation.
            self.languages[prefix] = [
                "en",
                *sorted(
                    p.parent.name
                    for p in directory.glob("??/index.html")
                    if re.fullmatch("[a-z]{2}", p.parent.name) and parse(p).get("lang", "").split("-")[0] == p.parent.name
                ),
            ]
        for slug in (*BROWSERS, "features"):
            self.languages["/apps/Extension/" + slug + "/"] = self.languages["/apps/Extension/"]
        for section in (*SECTIONS, *("install/" + name for name in INSTALL.values())):
            self.languages["/" + section + "/"] = self.languages["/"]

    def link(self, raw, source, lang, ids):
        if not raw or raw.startswith(("mailto:", "data:", "tel:", "javascript:")):
            return raw
        if raw.startswith("#"):
            if unquote(raw[1:]) in ids:
                return raw
            key = unquote(raw[1:]).lower().replace("️", "").strip("-")
            # Sphinx and GitHub differ on underscores, punctuation and case.
            # Only substitute a slug when the destination actually contains it.
            for candidate in (key, re.sub("[-_]+", "-", key), key.removesuffix("-1")):
                if candidate in ids:
                    return "#" + candidate
            for candidate in sorted(ids):
                if len(key) > 2 and candidate.startswith(key + "-"):
                    return "#" + candidate
            if "manual" in ids or source.startswith(HOME + "/docs/"):
                if key == "./troubleshooting#database":
                    return "/guide/troubleshooting/#database"
                if key in ("usage#run-archivebox-with-configuration-options", "run-archivebox-with-configuration-options"):
                    return "/reference/usage/#run-archivebox-with-configuration-options"
                if key == "manual-setup":
                    return "#option-c-bare-metal-setup"
                if key == "upgrading-archivebox-to-a-new-version":
                    return "#next-steps-upgrading-archivebox-to-a-new-version"
                if key == "next-steps":
                    return "/guide/install/#next-steps-add-some-urls-to-archive-and-try-out-cli--web-ui"
                if key == "ubuntudebian":
                    return "#ubuntu-debian-based-systems"
                if key == "bsd":
                    return "#freebsd"
                if key == "from-the-archiveorg--archive-it-teams":
                    return "#from-the-archive-org-archive-it-teams"
                if key == "contents":
                    return "#web-archiving-community"
                if key == "rclone":
                    return "#existing-rclone-mounts"
                if key.startswith("leader-election-"):
                    return "#leader-election-allows-sessions-to-be-forked--re-used-by-parallel-jobs"
                if key == "why-browser-sessions-need-maintenance":
                    return "#why-browser-sessions-break"
                if key.startswith("ensure-browser-sessions-"):
                    return "#monitors-health-and-autofixes-issues-before-they-break-your-workflows"
                return raw
        # Old release templates wrote raw wiki links relative to the manual
        # root. Their source pages now live one directory deeper.
        if source.startswith(HOME + "/docs/") and re.match(r"^[\w.-]+\.html(?:[?#]|$)", raw):
            source = "/".join(source.split("/")[:5]) + "/"
        url = urlsplit(urljoin(source, raw))
        fragment = unquote(url.fragment)
        if url.hostname == "github.com":
            repo = url.path.lower().rstrip("/")
            key = fragment.lower().replace("️", "").strip("-")
            if repo == "/archivebox/archivebox" and key in README_LINKS:
                return README_LINKS[key]
            if repo == "/archivebox/archivebox/issues/496" and fragment == "issuecomment-2080174235":
                return REST_API
            if repo == "/archivebox/archivebox-chat-bot" and not fragment and "manual" in ids:
                return "/agent/"
            if repo == "/archivebox/archivebox-extension" and not fragment:
                return "/apps/Extension/"
        if url.hostname == "github.com" and url.path == "/ArchiveBox/archivebox-chat-bot" and fragment:
            if fragment == "connect-your-apps":
                fragment = "connect-your-chat-apps"
            return "/agent/readme/#" + fragment.replace("️", "").strip("-")
        if url.hostname == "github.com" and url.path.lower().startswith("/archivebox/archivebox/wiki"):
            return wiki_url(url.path.split("/wiki", 1)[-1].strip("/"), url.fragment) or raw
        if url.hostname == "archivebox.io" and url.path == "/stable/":
            return "/docs/" + self.version + "/"
        if url.hostname == "debian.archivebox.io" and url.path in ("", "/"):
            return "/install/apt/"
        if url.hostname == "docs.archivebox.io":
            if url.path in ("", "/"):
                return "/docs/"
            if url.path == "/page/apidocs/":
                return "/docs/dev/apidocs/"
            if url.path.startswith(("/dev/", "/" + self.version + "/")):
                url = url._replace(netloc="archivebox.io", path="/docs" + url.path)
        if url.hostname not in HOSTS:
            return raw
        prefix = HOSTS[url.hostname]
        relative = re.sub(r"(^|/)index\.html$", r"\1", url.path.lstrip("/"))
        # Localized product URLs used to live at the root of each subdomain.
        first, _, rest = relative.partition("/")
        if first in self.languages.get(prefix, [])[1:] and (not rest or prefix == "/"):
            lang, relative = first, rest
        path = prefix + relative
        if path.startswith(("/docs/dev/", f"/docs/{self.version}/")):
            path = re.sub(r"\.html$", "/", path).replace("/Setting-Up-Storage/", "/Setting-up-Storage/")
        if prefix == "/tools/abxbus/" and "." not in relative:
            path = path.rstrip("/") + "/"
        if path == "/plugins/" and fragment == "media":
            fragment = "ytdlp"
        if path == "/plugins/" and fragment in self.plugins:
            path += fragment + "/"
            url = url._replace(fragment="")
        elif (
            path == "/plugins/"
            and fragment
            and fragment not in {"browser", "resources", "context", "plugin-gallery", "quickstart-heading"}
        ):
            return (
                "https://github.com/ArchiveBox/abx-plugins/tree/main/abx_plugins/plugins/" + fragment
                if fragment in ("base", "opencode", "opencode_providers")
                else "/plugins/"
            )
        elif path == "/agent/" and fragment in self.platforms:
            path += fragment + "/"
            url = url._replace(fragment="")
        elif path == "/" and fragment in SECTIONS:
            path = "/" + fragment + "/"
            url = url._replace(fragment="")
        elif path == "/" and fragment.startswith("install-"):
            method = fragment.removeprefix("install-").removeprefix("tab-")
            method = {"docker": "compose", "pip": "uv"}.get(method, method)
            if method in INSTALL:
                path = "/install/" + INSTALL[method] + "/"
        if path == "/" and fragment in README_LINKS:
            return README_LINKS[fragment]
        if path == "/tools/abxpkg/" and fragment in ("providers", "global-env", "resources"):
            path += "providers/"
        if lang in self.languages.get(path, []):
            path = language_path(lang, path)
        return url._replace(scheme="", netloc="", path=path).geturl()

    def anchor(self, el, target, dest):
        # The wiki links many option names to a single plugin. Link to
        # the actual row only when the plugin owns that option.
        if target.startswith("/plugins/"):
            option = content(el)
            if target.removeprefix("/plugins/").rstrip("/") in self.keys.get(option, ()):
                return target + "#" + option
        page, _, fragment = target.partition("#")
        if fragment and (route := self.redirects.get(page or dest, {}).get(unquote(fragment).lower())):
            return route.partition("#")[0] if el.xpath("ancestor::aside") else route
        return target

    def write(self, doc, path, source, date, *, title=None, description=None, image=None, language="en", article=False):
        dest = language_path(language, path)
        if dest in self.pages:
            raise ValueError("Duplicate page " + dest)
        self.pages[dest] = date[:10]
        canonical = HOME + dest
        head = doc.find("head")
        if not title:
            title = content(head.find("title"))
        # The wiki reuses the homepage shell, including its original metadata.
        # Describe each article from its own content, excluding sidebar links.
        bodies = doc.cssselect("main.manual > article, div[role=main].document")
        if bodies:
            description = description or describe(bodies[0], title)
            photos = bodies[0].cssselect('img[src][alt]:not([alt=""])')
            if photos and photos[0].get("src").startswith("/"):
                image = image or photos[0].get("src")
        description = description or meta(doc, "description") or describe(doc.find("body"), title)
        image = image or meta(doc, "og:image") or "/assets/social-card.png"
        image = urljoin(HOME, self.link(image, source, language, set()))
        source_image = image
        image, width, height, mime = social_image(self.output, HOME, image)
        if path.startswith("/live/") and path != "/live/":
            # The demo canvas fills the viewport. Give assistive technology
            # a persistent heading while the app replaces its loading status.
            name = title.partition(" · ")[0]
            doc.find(".//main").insert(0, E.h1(name, style="position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)"))
            title = name.removeprefix("ArchiveBox for ").removeprefix("ArchiveBox Server on ") + " live demo"
            description = f"Try {name} in your browser with the interactive ArchiveBox Live demo."
        elif path.endswith("/screenshots/"):
            headings = [content(h) for h in doc.cssselect("main h2")[:5]]
            if headings:
                description = title + ". " + ", ".join(headings) + "."
        elif path.startswith("/compare/") and description == title:
            description = f"{title}. Compare how each tool saves websites, organizes collections, and lets you search and export archived content."
        description = shorten(DESCRIPTIONS.get(dest, description))
        if path.startswith(("/guide/", "/reference/")):
            title = documentation_topic(title)
        title = page_title(TITLES.get(dest, title))
        # The app menus share a single source, leaving each site's own CTA and local links in place.
        for menu in doc.cssselect("header .abx-apps"):
            menu.getparent().replace(menu, deepcopy(self.apps))
        for node in doc.xpath(
            '//script[contains(@src,"language.js")] | //link[@rel="canonical" or @hreflang] | //meta[starts-with(@property,"og:") or starts-with(@name,"twitter:") or @name="description" or @name="robots" or @name="author" or @name="date"] | //title[parent::head]'
        ):
            node.drop_tree()
        # Keep local fragments local even inside Markdown sections extracted
        # from a different document. Give crawlers real links to every section.
        routes = [
            ("Guides", "/guide/"),
            ("Reference", "/reference/"),
            ("Apps", "/apps/"),
            ("Tools", "/tools/"),
            ("Comparison to Other Projects", "/compare/"),
            ("Documentation", "/docs/"),
            ("Community", "/community/"),
        ]
        if path == "/":
            routes = [(label, f"/{slug}/") for slug, label in SECTIONS.items() if slug != "install"] + routes
        if path == "/apps/Extension/":
            routes = [(browser.title(), path + browser + "/") for browser in (*BROWSERS, "features", "privacy")] + routes
        if path == "/agent/":
            routes = [(label, path + label.lower() + "/") for label in ("MCP", "Skill", "README")] + routes
        for footer in doc.cssselect(".abx-footer-bottom"):
            nav = E.p()
            for label, route in routes:
                if len(nav):
                    nav[-1].tail = " · "
                nav.append(E.a(LABELS[language].get(label, label), href=HOME + route))
            footer.append(nav)
        ids = {e.get("id") for e in doc.xpath("//*[@id]")}
        for el in doc.iter():
            if not isinstance(el.tag, str):
                continue
            for key in ("href", "src", "poster", "data-screenshot-src"):
                raw = el.get(key)
                if not raw:
                    continue
                if raw.startswith("#") and el.tag != "a":
                    continue
                # Always keep the source link pointed at GitHub, including the
                # wiki page whose other inbound links now target this article.
                if el.tag == "a" and el.get("class") == "abx-github":
                    continue
                if "/site-base/" in raw and not raw.startswith("https:"):
                    el.set(key, "/site-base/" + raw.split("/site-base/")[-1])
                else:
                    target = self.link(raw, source, language, ids)
                    if el.tag == "a" and key == "href":
                        target = self.anchor(el, target, dest)
                    if el.tag == "a" and not len(el) and el.text == raw and target.startswith("/"):
                        el.text = HOME + target
                    if key == "href" and target == dest and el.xpath("ancestor::aside"):
                        el.set("aria-current", "page")
                    el.set(key, target)
            if el.get("srcset") and "data:" not in el.get("srcset"):
                el.set(
                    "srcset",
                    ", ".join(
                        self.link(part.strip().split()[0], source, language, ids) + " " + " ".join(part.split()[1:])
                        for part in el.get("srcset").split(",")
                        if part.strip()
                    ),
                )
        if language == "en" and "/apidocs/" not in path:
            crosslink(doc, path)
        for link in doc.xpath('//a[starts-with(@href,"https://github.com/")]'):
            if link.text:
                link.text = link.text.replace("↗", "").rstrip()
            for node in link.iterdescendants():
                if node.tail:
                    node.tail = node.tail.replace("↗", "")
            if content(link) and not link.xpath(".//svg|.//img") and "fa-github" not in link.classes:
                if link.xpath('../a[@class="abx-source"]'):
                    continue
                # The plugin and package footers reserve one column for an icon.
                # A second badge would push the label into that narrow column.
                for badge in link.xpath('./span[@class="footer-link-icon"]'):
                    badge.drop_tree()
                link.classes.add("abx-github")
        # The existing footer SVG is already a separate source link. Put it
        # first and use the same foreground color as each inline label.
        head.append(
            E.style("""
            .abx-footer .abx-source{order:-1}
            a.abx-github::before{content:"";display:inline-block;width:1em;height:1em;vertical-align:-.13em;
                flex:none;margin-right:.32em;background-color:currentColor;
                mask:url(/assets/plugins/github.svg) center/contain no-repeat}
            .abx-header a.abx-github{white-space:nowrap;direction:ltr}
            /* Longer translated nav labels move Apps toward the left edge. */
            @media (min-width:1101px){
                .abx-header .abx-app-links{right:50%;translate:50% 0}
            }
            .footer-link-item.abx-github::before{justify-self:center;margin:.12em 0 0;font-size:1.25em}
            /* Embedded footers carry the source site's light theme into our dark footer. */
            .abx-footer .abx-footer-local :is(p,.ab-eyebrow,.footer-link-icon){color:inherit}
            .abx-footer-local :is(.footer-link-item,.footer-link-icon,.footer-meta,code){border-color:#67505e99}
            .abx-footer-local code{color:#e4d8e3;background:#ffffff0d}
            .footer-link-copy{overflow-wrap:anywhere}
            footer .abx-markdown{display:flex;flex-wrap:wrap;justify-content:center;align-items:baseline;
                gap:4px 8px;margin-top:20px;text-align:center;font-size:13px;line-height:1.6;color:#535965}
            .abx-footer .abx-markdown{color:#cebbc9}
            footer .abx-markdown a{min-width:0;color:inherit;text-decoration:underline;text-underline-offset:3px}
            footer .abx-markdown code{font:12px/1.6 monospace;white-space:normal;overflow-wrap:anywhere;
                background:none;padding:0;border:0;color:inherit}
            /* Preserve the full demo viewport and place the link below it. */
            body:has(>main.device){height:auto;overflow-y:auto;grid-template-rows:100dvh auto}
            main.device~footer{min-width:0;padding:0 16px 20px}
        """)
        )
        if path in ("/", "/agent/", "/install/"):
            # Tabs still work locally, but every destination is also an ordinary
            # crawlable link. Use the same labels as the visible tabs.
            links = E.p()
            for tab in doc.cssselect(".install-tab"):
                key = tab.get("id").removeprefix("install-tab-").removeprefix("tab-")
                if path == "/agent/":
                    route = path + key + "/"
                elif key in INSTALL:
                    route = "/install/" + INSTALL[key] + "/"
                else:
                    continue
                if len(links):
                    links[-1].tail = " · "
                links.append(E.a(content(tab), href=HOME + language_path(language, route)))
            for footer in doc.cssselect(".abx-footer-bottom"):
                footer.append(links)
        if not doc.cssselect("h1") and doc.cssselect("main h2"):
            heading = doc.cssselect("main h2")[0]
            heading.tag = "h1"
            head.append(E.style("main h1{font-size:clamp(2rem,4.3vw,3.5rem);line-height:1.05;letter-spacing:0}"))
        # Markdown embeds include decorative icons beside labels, plus
        # standalone badge links which need a name even if images are blocked.
        for img in doc.xpath("//img[not(@alt)]"):
            link = img.getparent()
            label = img.get("title", "")
            if link.tag == "a" and not content(link):
                badge = urlsplit(img.get("src", "")).path
                if badge.startswith("/badge/"):
                    parts = unquote(badge.split("/")[-1]).replace("_", " ").split("-")
                    label = " ".join(parts[:-1])
                else:
                    target = urlsplit(link.get("href", ""))
                    label = link.get("title") or (target.hostname or "") + target.path
            img.set("alt", label)
        for img in doc.xpath('//img[starts-with(@src, "/screenshots/")]'):
            # Older manuals reference retired capture recipes. Keep their text
            # and original headings, without publishing a broken image.
            if not (self.output / urlsplit(img.get("src")).path[1:]).is_file() and path.startswith(("/docs/", "/guide/")):
                img.drop_tree()
        doc.set("lang", language)
        if doc.cssselect(".abx-header .abx-nav"):
            head.append(E.link(rel="stylesheet", href="/header.css"))
            head.append(E.script(src="/header.js", defer="defer"))
        if language == "ar":
            doc.set("dir", "rtl")
        if image != source_image and image != HOME + "/assets/social-card.png":
            for img in doc.xpath('//img[@src=$src]', src=urlsplit(source_image).path):
                img.set("src", urlsplit(image).path)
        captions = doc.xpath('//img[@src=$src and @alt!=""]/@alt', src=urlsplit(image).path)
        image_alt = captions[0] if captions else title
        if image == HOME + "/plugins/assets/social-card.png":
            image_alt = "ArchiveBox Plugin Marketplace"
        title_node = E.title(title)
        head.append(title_node)
        head.append(E.link(rel="canonical", href=canonical))
        # Keep the original English page for agents even when the browser
        # selects a translated HTML page based on the reader's locale.
        self.markdown_paths[dest] = path
        markdown = HOME + path + "index.md"
        head.append(E.link(rel="alternate", type="text/markdown", href=markdown))
        # Text extractors can discard the head and even the anchor destination.
        # Keep the full URL in the body, outside the article exported as Markdown.
        footer = doc.find(".//footer")
        if footer is None:
            footer = E.footer()
            doc.find("body").append(footer)
        # Wrap between path segments on phones without inserting spaces into copied URLs.
        code = E.code(HOME + "/", dir="ltr")
        for part in re.findall(r"[^/]+/?", path + "index.md"):
            code.append(E.wbr())
            code[-1].tail = part
        footer.append(E.small(
            LABELS[language]["Give these docs to your AI Agents:"],
            E.a(code, href=markdown, type="text/markdown"),
            {"class": "abx-markdown"},
        ))
        head.append(E.link(rel="describedby", href=HOME + "/llms.txt"))
        head.append(E.link(rel="ai-catalog", href=HOME + AI_CATALOG))
        head.append(E.link(rel="api-catalog", href=HOME + API_CATALOG))
        if self.sphinx and not doc.xpath('//form[@toolname="search"]'):
            head.append(E.link(rel="search", type="application/opensearchdescription+xml", title="ArchiveBox", href="/opensearch.xml"))
            for tagline in footer.cssselect(".abx-footer-intro .abx-tagline"):
                form = E.form(
                    E.input({"aria-label": "Search documentation"}, type="search", name="q", placeholder="Search docs", required=""),
                    E.button("Search", type="submit"),
                    role="search", method="get", action=SEARCH, lang="en", dir="ltr",
                )
                search_tool(form, SEARCH_DESCRIPTION)
                tagline.addnext(form)
        locales = self.languages.get(path, [])
        if len(locales) > 1:
            for code in [*locales, "x-default"]:
                target = language_path("en" if code == "x-default" else code, path)
                head.append(E.link(rel="alternate", hreflang=code, href=HOME + target))
            head.append(E.script(src="/language.js", defer="defer"))
        authors = "ArchiveBox"
        tags = {
            "description": description,
            "author": authors,
            "date": date[:10],
            "robots": "index, follow, max-snippet:-1, max-image-preview:large, max-video-preview:-1",
            "og:site_name": "ArchiveBox",
            "og:type": "article" if article else "website",
            "og:locale": {"en": "en_US", "es": "es_ES", "fr": "fr_FR", "ru": "ru_RU", "zh": "zh_CN", "ar": "ar_SA"}.get(
                language, language
            ),
            "og:title": title,
            "og:description": description,
            "og:image": image,
            "og:image:width": str(width),
            "og:image:height": str(height),
            "og:image:type": mime,
            "og:image:alt": image_alt,
            "og:url": canonical,
            "twitter:card": "summary_large_image",
            "twitter:site": "@ArchiveBoxApp",
            "twitter:title": title,
            "twitter:description": description,
            "twitter:image": image,
            "twitter:image:alt": image_alt,
        }
        # Retain software-specific details, but replace legacy publisher URLs and stale page identities.
        graph = []
        for node in doc.xpath('//script[@type="application/ld+json"]'):
            data = json.loads(node.text)
            for item in data.get("@graph", [data]):
                if item.get("@type") == "SoftwareApplication" and not article:
                    item.update(
                        {
                            "url": canonical,
                            "@id": canonical + "#application",
                            "inLanguage": language,
                            "publisher": {"@id": HOME + "/#organization"},
                        }
                    )
                    graph.append(item)
            node.drop_tree()
        graph.extend(
            [
                {
                    "@type": "Organization",
                    "@id": HOME + "/#organization",
                    "name": authors,
                    "url": HOME + "/",
                    "logo": HOME + "/assets/icon.png",
                },
                {
                    "@type": "TechArticle" if article else "WebPage",
                    "@id": canonical,
                    "url": canonical,
                    "name": title,
                    "headline": title,
                    "description": description,
                    "inLanguage": language,
                    "image": image,
                    "dateModified": date,
                    "author": {"@id": HOME + "/#organization"},
                    "publisher": {"@id": HOME + "/#organization"},
                },
            ]
        )
        if path.startswith("/plugins/"):
            plugin_metadata(doc, path, HOME, graph)
        if article:
            tags["article:modified_time"] = date
        for key, value in tags.items():
            head.append(E.meta({"property" if key.startswith(("og:", "article:")) else "name": key, "content": value}))
        head.append(
            E.script(
                json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False).replace("<", "\\u003c"),
                type="application/ld+json",
            )
        )
        # Some themes repeat the viewport or put a large inline stylesheet
        # before the preview tags. Keep encoding and page identity first.
        for node in head.xpath('meta[@name="viewport" or @charset]'):
            node.drop_tree()
        for node in reversed(head[head.index(title_node):]):
            head.insert(0, node)
        head.insert(0, E.meta(name="viewport", content="width=device-width, initial-scale=1"))
        head.insert(0, E.meta(charset="utf-8"))
        # Wiki links can point forward to pages, Sphinx files or headings
        # that have not been rendered yet. Collect only authored references
        # and inbound documentation links, never template or bundle assets.
        self.anchors[dest] = set(doc.xpath("//@id | //a/@name", smart_strings=False))
        # Plain strings avoid keeping every lxml tree alive until publication.
        refs = {
            href
            for href in doc.xpath("//a/@href", smart_strings=False)
            if href.startswith(("/guide/", "/reference/", "/community/", "/compare/", "/agent/chat-bots/", "/docs/"))
        }
        if "manual" in ids:
            refs.update(doc.xpath("//main/aside//@href | //main/aside//@src", smart_strings=False))
            if dest.startswith(("/guide/", "/reference/", "/compare/", "/community/", "/docs/", "/agent/chat-bots/")):
                refs.update(doc.xpath("//main/article//@href | //main/article//@src", smart_strings=False))
        self.wiki_refs[dest] = refs
        self.save(doc, dest)

    def save(self, doc, dest, routes=None):
        if routes:
            # Browsers never send fragments in HTTP requests. Handle direct
            # bookmarks and edits to the hash without adding a Back-button loop.
            head = doc.find("head")
            head.append(
                E.script(
                    """
            (() => {
                const moved = new Map(Object.entries(%s));
                function follow() {
                    let key;
                    try { key = decodeURIComponent(location.hash.slice(1)); } catch { return; }
                    const target = moved.get(key.toLowerCase());
                    if (!target) return;
                    const url = new URL(target, location.origin);
                    url.search = location.search;
                    location.replace(url);
                }
                addEventListener("hashchange", follow);
                follow();
            })();
            """
                    % json.dumps(routes).replace("<", r"\u003c")
                ),
            )
        target = self.output / dest.lstrip("/")
        if dest.endswith("/"):
            target = target / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        text = html.tostring(doc, encoding="unicode", doctype="<!doctype html>")
        target.write_text(re.sub(r"<svg\b.*?</svg>", lambda m: SVG_NAME.sub(lambda n: SVG[n[0]], m[0]), text, flags=re.S))

    def sections(self, doc, lang, date):
        source = HOME + language_path(lang, "/")
        # Work from each translation's own markup. Section IDs survive translation,
        # whereas English headings and the order of attributes do not.
        for name in SECTIONS:
            section = doc.get_element_by_id(name)
            for method in [None, *INSTALL] if name == "install" else [None]:
                copy = deepcopy(doc)
                main = copy.cssselect("main")[0]
                main.clear()
                main.set("id", "top")
                part = deepcopy(section)
                main.append(part)
                path = "/" + name + "/"
                heading = part.cssselect("h2")[0]
                label = content(part.cssselect(".eyebrow")[0]) if name == "install" else LABELS[lang][SECTIONS[name]]
                if method:
                    path += INSTALL[method] + "/"
                    for panel in part.cssselect(".install-panel"):
                        if panel.get("id") != "install-" + method:
                            panel.drop_tree()
                    tab = part.get_element_by_id("install-tab-" + method)
                    tab.set("aria-current", "page")
                    tab.set("aria-selected", "true")
                    part.cssselect(".install-tabs")[0].attrib.pop("data-platform-group", None)
                    copy.find("body").append(
                        E.script(
                            "document.querySelector('.install-tab[aria-current]').scrollIntoView({inline:'center',block:'nearest'})"
                        )
                    )
                    heading.text = content(tab)
                    if method == "uv":
                        part.get_element_by_id("install-pip").set("open", "")
                        heading.text = "pip"
                    label = content(heading) + " · " + label
                    for anchor in part.cssselect(".install-tab"):
                        key = anchor.get("id").removeprefix("install-tab-")
                        anchor.set(
                            "href",
                            HOME
                            + language_path(
                                lang, "/install/" + INSTALL[key] + "/" if key in INSTALL else "/install/#install-" + key
                            ),
                        )
                    for script in copy.xpath('//script[contains(@src,"install.js")]'):
                        script.drop_tree()
                self.write(
                    copy,
                    path,
                    source,
                    date,
                    title=label,
                    description=(label + ". " if method else "") + describe(part.cssselect(".install-panel")[0] if method else part, content(heading)),
                    language=lang,
                    article=True,
                )

    def extension_pages(self, doc, source, lang, date):
        prefix = "/apps/Extension/"
        repo = "https://github.com/ArchiveBox/archivebox-browser-extension"
        stores = doc.get_element_by_id("get-the-extension").getnext().cssselect("a")
        labels = LABELS[lang]
        for slug in (*BROWSERS, "features"):
            detail = deepcopy(doc)
            main = detail.cssselect("main")[0]
            for child in list(main):
                main.remove(child)
            heading = doc.get_element_by_id("archivebox-browser-extension")
            subject = labels["Features"] if slug == "features" else slug.title()
            title = content(heading) + " · " + subject
            main.append(E.h1(title))
            detail.find("head").append(
                E.style("""
                main.markdown-body > p:first-of-type img[height]{width:30px;height:30px;vertical-align:middle;margin:0 .4em 0 0}
                main.markdown-body ol li img[width]{display:block;height:auto;max-height:none;width:auto;max-width:min(100%,720px);margin:1rem 0}
            """)
            )
            if slug == "features":
                main.append(deepcopy(doc.get_element_by_id("features").getnext()))
            else:
                store = next(a for a in stores if urlsplit(a.get("href")).hostname == BROWSERS[slug])
                main.append(E.p(deepcopy(store)))
                for section in ["setup", "importing-from-safari"] if slug == "safari" else ["setup"]:
                    start = doc.get_element_by_id(section)
                    main.append(deepcopy(start))
                    for sibling in start.itersiblings():
                        if sibling.tag in ("h2", "hr"):
                            break
                        main.append(deepcopy(sibling))
                main.append(E.h2(E.a(content(doc.get_element_by_id("screenshots")), href="/screenshots/"), id="screenshots"))
                screen = {"chrome": "chrome-web-store", "firefox": "firefox-add-ons", "safari": "import-bookmarks"}.get(
                    slug, "saved-urls"
                )
                main.append(
                    E.a(
                        E.img(src="/screenshots/" + screen + "-desktop.png", alt=EXTENSION[screen], loading="lazy"),
                        href="/screenshots/#" + screen,
                    )
                )
            main.append(
                E.p(
                    E.a(labels["Privacy"], href="/privacy/"),
                    " · ",
                    E.a(labels["Support"], href=repo + "/issues"),
                    " · ",
                    E.a(labels["Source code"], href=repo),
                )
            )
            self.write(
                detail,
                prefix + slug + "/",
                source,
                date,
                title=subject + " · " + content(heading).removeprefix("🗃 "),
                description=title + ". " + meta(doc, "description"),
                language=lang,
                article=True,
            )

    def plugin_pages(self, doc, source, date):
        cards = doc.cssselect(".plugin-card[id]")
        if {card.get("id") for card in cards} != self.plugins.keys():
            raise ValueError("Plugin catalog and public Git manifests differ")
        # The standalone repository uses a dialog. On archivebox.io only the
        # detail URL owns the body, so the catalog needs no dialog controller.
        for node in doc.xpath('//dialog[@id="plugin-modal"] | //script[contains(., "openModal(")]'):
            node.drop_tree()
        # Keep #browser pointing to the catalog even though the search field
        # now lives directly under the shared navigation, above the hero.
        toolbar = doc.get_element_by_id("browser")
        toolbar.attrib.pop("id")
        doc.cssselect(".abx-header")[0].addnext(toolbar)
        toolbar.set("role", "search")
        field = toolbar.cssselect(".searchbox")[0]
        field.tag = "div"
        field.attrib.pop("for")
        label = field.cssselect(".ab-label")[0]
        label.tag = "label"
        label.set("for", "plugin-search")
        label.text = "Search plugins"
        search = field.cssselect("input")[0]
        search.attrib.update(
            {
                "role": "combobox",
                "aria-controls": "plugin-results",
                "aria-expanded": "false",
                "aria-autocomplete": "list",
                "placeholder": "Search plugins",
            }
        )
        results = E.div(id="plugin-results", role="listbox", hidden="")
        results.set("aria-label", label.text)
        field.append(results)
        header = doc.cssselect(".abx-header")[0]
        header.cssselect('a[href$="#context"]')[0].drop_tree()
        header.cssselect('a[href$="#browser"]')[0].text = "Plugins"
        header.cssselect('a[href$="#resources"]')[0].set("href", "./resources/")
        header.cssselect(".abx-cta")[0].set("href", "#plugin-search")
        for asset in ("catalog.js", "catalog.css", "plugin-off.png", "plugin-on.png"):
            shutil.copyfile(HERE / asset, self.output / "plugins" / asset)
        doc.find("head").append(E.link(rel="stylesheet", href="./catalog.css"))
        doc.find("body").append(E.script(src="./catalog.js", defer=""))
        routes = self.redirects["/plugins/"] = {
            "media": "/plugins/ytdlp/",
            "sociallist": "/plugins/discussions/",
            "resources": "/plugins/resources/",
            "context": "/plugins/resources/#context",
        }
        # The original link lists live once on Resources, not in every footer.
        links = doc.get_element_by_id("resources")
        doc.cssselect(".abx-footer-local")[0].drop_tree()
        # The upstream template puts its footer inside main. Keep the shared
        # footer when replacing the catalog with a Markdown article.
        doc.find("body/main").addnext(doc.cssselect("footer.abx-footer")[0])
        shell = deepcopy(doc)
        doc.cssselect(".catalog")[0].set("id", "browser")
        doc.cssselect(".catalog__head .ab-eyebrow")[0].drop_tree()
        doc.cssselect(".catalog__head h2")[0].text = "Plugins"
        for node in shell.cssselect(
            ".hero, .result-count, dialog, script:not([src]), .catalog > .ab-container > :not(#plugin-gallery)"
        ):
            node.drop_tree()
        resources(self, shell, links, source, date)
        # Reuse Quickstart's keyboard navigation and fragment handling. Both
        # commands remain readable without JavaScript and in the Markdown export.
        shell.find("body").append(E.script(src=HOME + "/install.js", defer=""))
        gallery = shell.get_element_by_id("plugin-gallery")
        gallery.clear()
        gallery.tag = "article"
        gallery.set("id", "plugin-gallery")
        shell.find("head").append(
            E.style(
                """#plugin-gallery{min-width:0}.run-tab-panel{display:block}.plugin-body{overflow-wrap:anywhere}
                .plugin-body .plugin-screenshots{display:grid;grid-template-columns:1fr;gap:20px}
                .plugin-screenshots > div{display:flex;gap:12px;align-items:start}
                .plugin-screenshots figure{margin:0;min-width:0;flex:var(--ratio) 1 0}
                .plugin-screenshots img{display:block;width:100%;height:auto;object-position:center}
                .plugin-screenshots figcaption{font-size:13px;text-align:center;color:var(--ab-fg-muted);padding:.4em}
                @media(max-width:700px){.plugin-screenshots > div{flex-direction:column}
                    .plugin-screenshots figure{width:100%;flex:auto}}
                .plugin-files{display:flex;flex-wrap:wrap;gap:1em}
                .plugin-info-card ul{margin:0;padding:0;list-style:none;font-size:14px}
                .plugin-info-card li+li{margin-top:.55em}
                .plugin-info-card li code{display:block}
                .plugin-info-card li a.abx-github{display:flex;align-items:baseline}
                .plugin-body > p,.plugin-intro p{max-width:80ch;line-height:1.55}
                .plugin-body .plugin-modal-description{font-size:1rem}
                .plugin-body .run-tab-panel{white-space:pre-wrap;overflow-wrap:anywhere}
                .config-table-wrap{overflow:auto}.config-table{min-width:540px}
                .plugin-body :target:not(.install-panel){background:#fff1d4}"""
            )
        )
        self.captures = screenshots(self.plugin_root, self.plugins, self.output)
        for card in cards:
            for img in card.xpath('.//img[@data-screenshot-src or @class="plugin-card__screenshot"]'):
                url = img.get("data-screenshot-src", img.get("src", ""))
                if url.startswith(HOME + "/screenshots/") and not (self.output / urlsplit(url).path[1:]).is_file():
                    (img.getparent() if img.getparent().tag == "a" else img).drop_tree()
            path = "/plugins/" + card.get("id") + "/"
            title = content(card.cssselect("h2")[0])
            detail = deepcopy(shell)
            article = detail.get_element_by_id("plugin-gallery")
            body = card.cssselect(".plugin-body")[0]
            intro = body.cssselect(".plugin-modal-description")[0]
            intro.attrib.pop("hidden", None)
            links = body.cssselect(".plugin-source")[0]
            links.attrib.pop("hidden", None)
            heading = E.header(deepcopy(card.cssselect(".plugin-icon")[0]), E.h1(title))
            intro.set("id", "description")
            article.append(body)
            commands = body.cssselect(".run-tabs")[0]
            # Keep the commands beside the introduction without narrowing the
            # settings tip, gallery or configuration table below it.
            body.insert(0, E.div({"class": "plugin-intro"}, E.div(heading, intro, links), commands))
            tabs = E.nav({"class": "install-tabs", "aria-label": "Run with"})
            commands.replace(commands.cssselect(".run-tabs-bar")[0], tabs)
            for tool, docs in (("archivebox", "/reference/cli/"), ("abx-dl", "/tools/abx-dl/")):
                command = commands.cssselect(f'[data-run-panel="{tool}"]')[0]
                tab = E.a(tool, {"class": "install-tab", "id": "tab-" + tool, "href": "#run-" + tool})
                tabs.append(tab)
                commands.append(
                    E.div(
                        {"class": "install-panel", "id": "run-" + tool, "aria-labelledby": tab.get("id")},
                        E.h2(E.a(E.span(tool + " "), "CLI example", href=HOME + docs)),
                        command,
                    )
                )
            manifest = self.plugins[card.get("id")]
            # Other *_ENABLED switches can control individual features. Only
            # the plugin's own switch determines whether it needs an opt-in.
            key = card.get("id").upper() + "_ENABLED"
            if manifest.get("properties", {}).get(key, {}).get("default") is False:
                body.cssselect(".plugin-info-grid")[0].addprevious(
                    E.aside(
                        {"class": "ab-card plugin-enable-tip"},
                        E.span(
                            {"aria-hidden": "true"},
                            E.img(src="./plugin-off.png", alt="", width="39", height="24"),
                            E.img(src="./plugin-on.png", alt="", width="39", height="24"),
                        ),
                        E.div(
                            E.strong("Off by default"),
                            E.div("Turn on ", E.a(title, href="#" + key), " in ArchiveBox settings before using it."),
                        ),
                    )
                )
            render_screenshots(body, self.captures[card.get("id")], title, self.output / path.strip("/"))
            for table in body.cssselect(".config-table"):
                table.set("id", "configuration")
                for header in table.cssselect("thead th"):
                    header.set("scope", "col")
                for code in table.cssselect("tr td:first-child > code:first-child"):
                    key = content(code)
                    code.getparent().tag = "th"
                    code.getparent().set("scope", "row")
                    code.getparent().getparent().set("id", key)
                    self.keys.setdefault(key, []).append(card.get("id"))
            images = body.cssselect(".plugin-screenshots img[src]")
            contributions(card, body, self.plugin_root, self.plugin_revision, manifest)
            # Additional lines can contain service disclosures. Keep them on
            # the page, and use only the plugin's opening line in compact tabs.
            summary = manifest["description"].splitlines()[0].strip()
            if not summary.endswith("..."):
                summary = summary.removesuffix(".")
            for panel in body.cssselect(".plugin-info-card"):
                panel.tag = "section"
                for heading in panel.xpath("./span"):
                    heading.tag = "h2"
            self.write(
                detail,
                path,
                source,
                date,
                title=f"{title} ArchiveBox Plugin - {summary}",
                description=content(intro),
                image=images[0].get("src") if images else None,
                article=True,
            )
            routes[card.get("id")] = path
            card.tag = "a"
            card.set("href", HOME + path)
            card.cssselect("h2")[0].tag = "h3"
            card.cssselect("summary")[0].drop_tag()
        gallery = doc.get_element_by_id("plugin-gallery")
        gallery.tag = "nav"
        gallery.set("aria-label", "Plugins")
        doc.find("head").append(
            E.style("""
            a.plugin-card{display:block;color:inherit;text-decoration:none}
            a.plugin-card[hidden]{display:none}
            a.plugin-card:is(:hover,:focus-visible) .plugin-card__frame{
                border-color:var(--ab-accent);background:color-mix(in srgb,var(--ab-accent-wash) 45%,var(--ab-bg-elev))}
        """)
        )

    def agents(self, doc, source, date):
        doc.get_element_by_id("agent").cssselect("h2")[0].set("id", "quickstart")
        doc.cssselect(".hero .shot")[0].set("id", "screenshots")
        for name in sorted(self.platforms):
            detail = deepcopy(doc)
            for node in detail.cssselect("main > section:not(#chat), .install-panel:not(#" + name + ")"):
                node.drop_tree()
            panel = detail.get_element_by_id(name)
            panel.set("id", "setup")
            detail.find("head").append(
                E.style(
                    "section#setup.install-panel{background:transparent;grid-template-columns:repeat(2,minmax(0,1fr))}@media(max-width:850px){section#setup.install-panel{grid-template-columns:minmax(0,1fr)}}"
                )
            )
            panel[-1].set("id", "screenshots")
            heading = detail.get_element_by_id("chat").cssselect("h2")[0]
            heading.text = content(panel.cssselect("h3")[0])
            detail.get_element_by_id("tab-" + name).set("aria-current", "page")
            detail.get_element_by_id("tab-" + name).set("aria-selected", "true")
            for a in detail.cssselect(".install-tab"):
                a.set("href", HOME + "/agent/" + a.get("id")[4:] + "/")
            # Retain the existing copy button without the single-page tab handler.
            for script in detail.xpath('//script[contains(@src,"install.js")]'):
                script.set("src", "./copy.js")
            images = panel.cssselect(".shot img")
            self.write(
                detail,
                "/agent/" + name + "/",
                source,
                date,
                title=heading.text + " · ArchiveBox Agent",
                description=describe(panel, heading.text),
                image=images[0].get("src") if images else None,
                article=True,
            )

    def mount(self, directory, host, prefix):
        src = "https://" + host
        build = directory / "build.json"
        date = json.loads(build.read_text()).get("generatedAt", self.date) if build.exists() else self.date
        target = self.output / prefix.lstrip("/")

        # Only copy files that belong to this component. Never mutate the inputs,
        # including capture timestamps, filenames and per-gallery manifests.
        def ignore(folder, names):
            return [
                n
                for n in names
                if n.endswith(".html")
                or n in {"CNAME", "robots.txt", "sitemap.xml", "SHA256SUMS", "language.js", "tests"}
                or (prefix != "/" and n == "site-base")
            ]

        shutil.copytree(directory, target, ignore=ignore, dirs_exist_ok=True)
        if prefix == "/agent/":
            js = (target / "install.js").read_text()
            (target / "copy.js").write_text(js[js.index("const copy =") :])
        for page in sorted(directory.rglob("index.html")):
            relative = page.relative_to(directory).parent.as_posix()
            relative = "" if relative == "." else relative + "/"
            lang = relative.strip("/") if relative.strip("/") in self.languages[prefix] else "en"
            path = prefix if lang != "en" else prefix + relative
            if path == "/apps/Android/live/":
                continue
            if prefix == "/" and path not in ("/", "/screenshots/"):
                continue
            if path in ("/live/runtime/", "/live/server/"):
                shutil.copyfile(page, target / relative / "index.html")
                continue
            doc = parse(page)
            if path == "/tools/abxpkg/vm/":
                # The embedded terminal needs its own minimal shell, even when
                # opened directly in a tab. Only update its document title.
                heading = doc.find("head/title")
                heading.text = page_title(heading.text)
                (target / relative / "index.html").write_bytes(html.tostring(doc, doctype="<!doctype html>", encoding="utf-8"))
                continue
            if relative == "screenshots/":
                captions(doc, target, prefix)
                if prefix == "/":
                    # GitHub retains underscores in plugin headings, whereas
                    # the gallery uses hyphenated image names.
                    doc.cssselect(".screenshot-content h1")[0].set("id", "ui-screenshots")
                    for item in doc.cssselect("article[id]"):
                        name = item.get("id")
                        if name.startswith("snapshot-view-"):
                            legacy = "snapshot-view-" + name.removeprefix("snapshot-view-").replace("-", "_")
                            if legacy != name:
                                item.insert(0, E.span(id=legacy))
                        if name == "machines" and not doc.xpath('//*[@id="machine-detail"]'):
                            item.insert(0, E.span(id="machine-detail"))
            if path == "/":
                self.sections(doc, lang, date)
                for anchor in doc.cssselect("header .abx-nav > a, footer a"):
                    key = anchor.get("href", "").partition("#")[2]
                    if key in SECTIONS:
                        anchor.set("href", HOME + language_path(lang, "/" + key + "/"))
            if path == "/apps/Extension/":
                self.extension_pages(doc, src + "/" + relative, lang, date)
            if path == "/plugins/":
                self.plugin_pages(doc, src + "/", date)
                self.write(
                    doc, path, src + "/", date,
                    description="Browse ArchiveBox plugins for saving web pages, videos, screenshots, and metadata. Explore examples, dependencies, and settings for ArchiveBox and abx-dl.",
                )
                continue
            if path == "/agent/":
                self.agents(doc, src + "/", date)
                for tab in doc.cssselect(".install-tab"):
                    tab.set("href", HOME + "/agent/" + tab.get("id")[4:] + "/")
                for script in doc.xpath('//script[contains(@src,"install.js")]'):
                    script.set("src", "./copy.js")
                # Older links use #slack, #zulip, etc. Keep the original IDs and
                # show the selected platform without running the tab controller.
                doc.find("body").append(
                    E.script("""function platform(){
                    const panels = [...document.querySelectorAll('.install-panel')];
                    const current = panels.find(p=>p.id === location.hash.slice(1)) || panels[0];
                    for(const panel of panels) panel.hidden=panel!==current;
                    document.getElementById('tab-'+current.id).setAttribute('aria-selected','true');
                } platform();addEventListener('hashchange',platform);""")
                )
            if path == "/tools/abx-dl/":
                doc.cssselect("main img")[0].set("id", "screenshots")
                doc.get_element_by_id("usage").addnext(E.span(id="examples"))
            if path == "/tools/abxpkg/":
                path = "/tools/abxpkg/providers/"
                doc.get_element_by_id("plugin-gallery").tag = "section"
            self.write(doc, path, src + "/" + relative, date, language=lang)

    def verify(self):
        # Repository checks run before mounting. Only the finished HTML can
        # tell us whether an app link still reaches its translated destination,
        # or a wiki link reaches the right plugin configuration row.
        ids = {}
        links = {}
        for path in self.pages:
            file = self.output / path.lstrip("/")
            doc = parse(file / "index.html" if file.is_dir() else file)
            if doc.xpath('//link[@rel="canonical"]/@href') != [HOME + path] or meta(doc, "og:url") != HOME + path:
                raise ValueError("Incorrect canonical URL for " + path)
            page = verify_metadata(doc, HOME + path)
            markdown = HOME + self.markdown_paths[path] + "index.md"
            if doc.xpath('//link[@rel="alternate" and @type="text/markdown"]/@href') != [markdown]:
                raise ValueError("Incorrect Markdown URL for " + path)
            footer = doc.cssselect("footer .abx-markdown a")
            if len(footer) != 1 or footer[0].get("href") != markdown or content(footer[0]) != markdown:
                raise ValueError("Incorrect Markdown footer on " + path)
            if self.sphinx and self.markdown_paths[path] == "/":
                if doc.xpath('//form[@toolname="search" and @toolautosubmit]/@action') != [SEARCH] or SEARCH not in self.pages:
                    raise ValueError("Missing documentation search on " + path)
            ids[path] = set(doc.xpath("//@id | //a/@name", smart_strings=False))
            if path.startswith("/plugins/"):
                verify_plugin_metadata(doc, HOME + path, page)
                if not {"plugin-search", "plugin-results"} <= ids[path]:
                    raise ValueError("Missing plugin search on " + path)
                if len(doc.cssselect("body > footer.abx-footer")) != 1 or doc.cssselect(".abx-footer-local"):
                    raise ValueError("Expected only the shared footer on " + path)
            if path == "/plugins/":
                cards = doc.cssselect(".plugin-card")
                if not cards or doc.cssselect("dialog.plugin-modal, .plugin-body"):
                    raise ValueError("Expected the plugin catalog to contain links only")
                for card in cards:
                    if card.tag != "a" or card.get("href") != "/plugins/" + card.get("id") + "/":
                        raise ValueError("Missing plugin page link for " + card.get("id"))
            elif path.startswith("/plugins/") and path.split("/")[2] in self.plugins:
                name = path.split("/")[2]
                folder = self.plugin_root / name
                manifest = self.plugins[name]
                summary = manifest["description"].splitlines()[0].strip().rstrip(".")
                if page["name"].rstrip(".") != f"{manifest['title']} ArchiveBox Plugin - {summary}":
                    raise ValueError(f"Incorrect plugin title on {path}")
                tabs = doc.cssselect(".run-tabs .install-tab")
                panels = doc.cssselect(".run-tabs .install-panel")
                if len(tabs) != 2 or [tab.get("href") for tab in tabs] != ["#" + panel.get("id") for panel in panels]:
                    raise ValueError(f"Missing command tab or example on {path}")
                key = name.upper() + "_ENABLED"
                off = doc.cssselect(f"tr#{key} .cfg-default .cfg-bool-false")
                links_to_settings = [a.get("href") for a in doc.cssselect(".plugin-enable-tip a")]
                if links_to_settings != (["#" + key] if off else []):
                    raise ValueError(f"Enable tip disagrees with the configuration table on {path}")
                expected_files = {url for url, _ in self.captures[name].values()}
                actual = doc.xpath('//*[@id="screenshots"]//img[@alt]/@src')
                if set(actual) != expected_files or len(actual) != len(expected_files):
                    raise ValueError(f"Incomplete or duplicate screenshots for {path}")
                expected = {
                    "description",
                    "configuration",
                    *(key for key, _ in plugin_modules(folder)),
                }
                if manifest.get("importers"):
                    expected.add("importers")
                if any(plugin_commands(folder, manifest)):
                    expected.add("commands")
                if any((folder / "templates").rglob("*.html")):
                    expected.add("templates")
                if not expected <= ids[path] or doc.cssselect(".plugin-body .empty-state"):
                    raise ValueError(f"Incomplete plugin page {path}: {expected - ids[path]}")
            for ref in doc.xpath('//@href | //@src | //@poster | //@data-screenshot-src | //meta[@property="og:image"]/@content'):
                if ref.startswith(("data:", "javascript:")):
                    continue
                url = urlsplit(urljoin(HOME + path, ref))
                if url.hostname == "archivebox.io":
                    links.setdefault((unquote(url.path), unquote(url.fragment)), path)
        for source, routes in self.redirects.items():
            for old, destination in routes.items():
                page, _, fragment = destination.partition("#")
                links[page, fragment] = source + "#" + old
        # The generated guide index always uses the shared sidebar, even
        # when a wiki revision omits Quickstart or changes its headings.
        aside = parse(self.output / "guide/index.html").cssselect("main.manual aside")[0]
        selector = "h1,h2,h3,h4,h5,h6,a"
        for source, rendered in zip(self.sidebar.cssselect(selector), aside.cssselect(selector), strict=True):
            if source.tag != rendered.tag:
                raise ValueError(f"Sidebar differs from _Sidebar.md at {content(source)}")
            raw = source.get("href")
            if raw is not None:
                target = self.link(raw, HOME + "/", "en", ids["/guide/"])
                expected = self.anchor(source, target, "/guide/")
                expected = self.sidebar_repairs.get(expected, expected)
                if rendered.get("href") != expected:
                    raise ValueError(f"Expected {content(source)} to link to {expected}, got {rendered.get('href')}")
            # Literal URL labels follow the rewritten href. GitHub links
            # use the site's icon in place of the wiki's external arrow.
            label = content(source).replace("↗", "").strip()
            if label != content(rendered).replace("↗", "").strip() and label != raw and not source.xpath(".//a[.=@href]"):
                raise ValueError(f"Sidebar differs from _Sidebar.md at {content(source)}")
        for dest, (file, _, article) in self.moved.items():
            # Verify the actual extracted content, independent of which
            # sections this wiki revision contains or what they link to.
            for heading in article.xpath("./h1[@id] | ./h2[@id] | ./h3[@id]"):
                anchor = heading.get("id")
                if anchor not in ids[dest]:
                    raise ValueError(f"Missing section {file.name}#{anchor} on {dest}")
        if "/guide/screenshots/" in self.pages:
            raise ValueError("Duplicate screenshots guide")
        for href in self.skill_links:
            url = urlsplit(href)
            page = url.path.removesuffix("index.md")
            if self.markdown_paths.get(page) != page:
                raise ValueError(f"{SKILL} must link to an English page: {href}")
            links[url.path, unquote(url.fragment)] = SKILL
        for (target, fragment), source in links.items():
            if not (self.output / target.lstrip("/")).exists():
                raise ValueError(f"{source} links to missing {target}")
            if fragment and target in ids and fragment not in ids[target]:
                raise ValueError(f"{source} links to missing {target}#{fragment}")
        print(f"Verified {len(links)} local destinations")

    def resolve_wiki_links(self):
        # Only repair references affected by editorial changes. The final
        # check still crawls every file, link and fragment in the output.
        reported = set()

        def resolve(source, ref):
            url = urlsplit(urljoin(HOME + source, ref))
            if url.hostname != "archivebox.io":
                return ref
            original = url.path
            page, fragment = unquote(url.path), unquote(url.fragment)
            if page in self.aliases and page not in self.pages:
                page = self.aliases[page]
                url = url._replace(path=page)
            if page not in self.pages and page.rstrip("/") + "/" in self.pages:
                page = page.rstrip("/") + "/"
                url = url._replace(path=page)
            if page in self.anchors:
                if not fragment or fragment in self.anchors[page]:
                    return ref if url.path == original else url._replace(scheme="", netloc="").geturl()
                # The heading was renamed. Retain the destination page
                # and query string instead of shipping a dead fragment.
                result = url._replace(scheme="", netloc="", fragment="").geturl()
            else:
                # An asset or historical alias may exist outside the sitemap.
                file = self.output / page.lstrip("/")
                if file.is_file() or (file / "index.html").is_file():
                    return ref
                result = None
            if (page, fragment) not in reported:
                print(f"::warning::Unresolved wiki link on {source}: {ref} ({'using ' + result if result else 'keeping label'})")
                reported.add((page, fragment))
            return result

        for source, refs in self.wiki_refs.items():
            changes = {ref: target for ref in sorted(refs) if (target := resolve(source, ref)) != ref}
            if source == "/guide/":
                self.sidebar_repairs = changes
            routes = self.redirects.get(source)
            if not changes and not routes:
                continue
            # Only the homepage has historical links into arbitrary wiki
            # headings. Generated section and plugin redirects stay strict.
            if source == "/" and routes:
                routes = self.redirects[source] = {key: target for key, ref in routes.items() if (target := resolve(source, ref))}
            file = self.output / source.lstrip("/")
            doc = parse(file / "index.html" if file.is_dir() else file)
            for node in doc.xpath("//a[@href] | //img[@src]"):
                attr = "href" if node.tag == "a" else "src"
                ref = node.get(attr)
                if ref in changes:
                    if changes[ref]:
                        node.set(attr, changes[ref])
                    elif attr == "href":
                        del node.attrib[attr]
                    else:
                        node.drop_tree()
            self.save(doc, source, routes)

    def finish(self):
        sitemap = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
        for path, date in sorted(self.pages.items()):
            url = ET.SubElement(sitemap, "url")
            ET.SubElement(url, "loc").text = HOME + path
            ET.SubElement(url, "lastmod").text = date
        ET.indent(sitemap)
        ET.ElementTree(sitemap).write(self.output / "sitemap.xml", encoding="utf-8", xml_declaration=True)
        # Keep crawling open and express search and retrieval separately from training.
        (self.output / "robots.txt").write_text(
            f"User-agent: *\nAllow: /\nContent-Signal: search=yes, ai-input=yes\n\nSitemap: {HOME}/sitemap.xml\n"
            f"Agentmap: {HOME}{AI_CATALOG}\n"
        )
        if self.sphinx:
            search = ET.Element("OpenSearchDescription", xmlns="http://a9.com/-/spec/opensearch/1.1/")
            ET.SubElement(search, "ShortName").text = "ArchiveBox"
            ET.SubElement(search, "Description").text = SEARCH_DESCRIPTION
            ET.SubElement(search, "Url", type="text/html", template=HOME + SEARCH + "?q={searchTerms}")
            ET.SubElement(search, "Language").text = "en"
            ET.indent(search)
            ET.ElementTree(search).write(self.output / "opensearch.xml", encoding="utf-8", xml_declaration=True)

        # Pages is a static host. Alias files contain only navigation, never
        # article text, and preserve the original query and fragment.
        aliases = {}

        def redirect(old, target, title, default_hash="", lang="en"):
            if old in self.pages:
                raise ValueError("Alias conflicts with page " + old)
            aliases[old] = target
            alias = self.output / old.lstrip("/")
            if old.endswith("/"):
                alias /= "index.html"
            alias.parent.mkdir(parents=True, exist_ok=True)
            alias.write_text(
                f'<!doctype html><html lang="{lang}"><head><title>{page_title(title)}</title>'
                f'<link rel="canonical" href="{HOME + target}"><meta name="robots" content="noindex, follow">'
                f'<script>location.replace("{target}"+location.search+(location.hash||"{default_hash}"))</script>'
                f'<noscript><meta http-equiv="refresh" content="0;url={target + default_hash}"></noscript>'
                f'</head><body><a href="{target + default_hash}">{title}</a></body></html>'
            )

        # Keep links into the renamed discussion viewer, including screenshot anchors.
        if "/plugins/discussions/" in self.pages and "/plugins/sociallist/" not in self.pages:
            redirect("/plugins/sociallist/", "/plugins/discussions/", "Discussions")

        # Serve old Sphinx bookmarks without duplicating the manual or
        # including redirect files in the sitemap.
        for path in self.pages:
            if not re.fullmatch(r"/docs/[^/]+/.+/", path):
                continue
            old = path.rstrip("/") + ".html"
            redirect(old, path, "ArchiveBox")
            if old.endswith("/Setting-up-Storage.html"):
                redirect(old.replace("Setting-up-Storage", "Setting-Up-Storage"), path, "ArchiveBox")
        # Published articles supersede historical aliases. Removed pages
        # must not leave redirects pointing at nonexistent files.
        for alias, target, label in [
            *((old, new, "ArchiveBox") for old, new in self.aliases.items()),
            ("/apps/Android/live/", "/live/android/", "ArchiveBox Live"),
            ("/guide/web-archiving-community/", "/community/", "Web Archiving Community"),
            ("/guide/integrating-with-slack/", "/agent/chat-bots/", "Chat Bots"),
            ("/guide/screenshots/", "/screenshots/", "ArchiveBox UI Screenshots"),
            ("/compare/WebRecorder-vs-ArchiveBox/", "/compare/Browsertrix-vs-ArchiveBox/", "Browsertrix vs ArchiveBox"),
        ]:
            if target in self.pages and alias not in self.pages:
                redirect(alias, target, label)
        for file, _ in self.articles.values():
            target = f"/reference/{file.stem.lower()}/"
            if target not in self.pages:
                continue
            # On a case-insensitive filesystem the wiki spelling already opens the same file.
            for alias in (f"/reference/{file.stem}/", f"/docs/dev/reference/{file.stem}/", "/docs/dev" + target):
                if not (self.output / alias.lstrip("/")).exists():
                    redirect(alias, target, file.stem.replace("-", " "))
        for route in ("ios", "android", "windows", "extension", "electron", "macos"):
            name = {"ios": "iOS", "macos": "iOS"}.get(route, route.title())
            redirect(
                "/app/" + route + "/", "/apps/" + name + "/", "ArchiveBox", "#archivebox-serverapp" if route == "macos" else ""
            )
        for lang in self.languages["/apps/iOS/"]:
            redirect(
                language_path(lang, "/apps/macOS/"),
                language_path(lang, "/apps/iOS/"),
                "ArchiveBox.app",
                "#archivebox-serverapp",
                lang,
            )
        self.resolve_wiki_links()
        publish_markdown(self.output, self.markdown_paths, aliases, HOME, self.demo)
        self.verify()
        print(f"Built {len(self.pages)} pages, {len(self.plugins)} plugins, {len(self.platforms)} chat platforms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("core", "inputs", "archivebox", "wiki", "abxbus", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--sphinx", type=Path)
    parser.add_argument("--readmes", type=Path, required=True)
    parser.add_argument("--plugins", type=Path, required=True)
    parser.add_argument("--stable", type=Path)
    parser.add_argument("--version", default="v0.9.77")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    site = Site(args.core, args.inputs, args.output, revision_date(args.archivebox), args.plugins, args.sphinx)
    site.articles, site.moved, site.redirects, site.aliases = prepare_guides(args.wiki)
    site.redirects["/"] = README_LINKS.copy()
    site.version = args.version
    site.mount(args.core, "archivebox.io", "/")
    # Keep the live capture fixtures byte-for-byte intact, outside the page templates and sitemap.
    shutil.copytree(args.core / "tests", args.output / "tests")
    for domain, (repo, prefix) in SITES.items():
        site.mount(args.inputs / repo, domain + ".archivebox.io", prefix)
    for asset in ("language.js", "header.css", "header.js"):
        shutil.copyfile(HERE / asset, args.output / asset)
    documents(site, args)
    for source, version in ((args.sphinx, "dev"), (args.stable, args.version)):
        if not source:
            continue
        prefix = "/docs/" + version + "/"
        dest = site.output / prefix.strip("/")
        shutil.copytree(source, dest, ignore=shutil.ignore_patterns(".doctrees", "*.html", ".buildinfo"))
        publish_date = (
            site.date
            if version == "dev"
            else subprocess.check_output(["git", "log", "-1", "--format=%cI", version], cwd=args.archivebox, text=True).strip()
        )
        if version == "dev" and (source / "build.json").is_file():
            publish_date = json.loads((source / "build.json").read_text())["generatedAt"]
        for page in source.rglob("*.html"):
            if page.name != "index.html":
                raise ValueError(f"Expected Sphinx dirhtml output, found {page}")
            relative = page.relative_to(source).as_posix()
            doc = parse(page)
            path = prefix + relative.removesuffix("index.html")
            title, description = sphinx_page(doc, prefix, path)
            site.write(doc, path, HOME + prefix + relative, publish_date, article=True, title=title, description=description)
    site.finish()
