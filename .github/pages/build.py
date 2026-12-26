# /// script
# requires-python = ">=3.13"
# dependencies = ["lxml>=6,<7", "cssselect>=1.3,<2", "cmarkgfm>=2024", "nh3>=0.3,<0.4", "html5lib==1.1"]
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

from sources import SITES
from screenshots import captions
from manual import documents, register, wiki_url

HOME = "https://archivebox.io"
HOSTS = {host + ".archivebox.io": prefix for host, (_, prefix) in SITES.items()}
HOSTS.update(
    {
        "linux.archivebox.io": "/apps/Electron/",
        "abxbus.archivebox.io": "/tools/abxbus/",
        "community.archivebox.io": "/community/",
        "archivebox.io": "/",
    }
)
INSTALL = {"compose": "docker", "uv": "pip", "brew": "brew", "apt": "apt", "hosting": "hosted"}
SECTIONS = ("features", "use-cases", "install", "configuration", "inputs-and-outputs", "layout-security", "background")
HERE = Path(__file__).parent
# lxml's HTML parser folds names to lowercase, including case-sensitive SVG icons.
SVG = {**adjustSVGAttributes, "lineargradient": "linearGradient", "radialgradient": "radialGradient", "clippath": "clipPath"}
SVG_NAME = re.compile(r"(?<=[< /])(" + "|".join(SVG) + r")(?=[=> ])")


def content(node):
    return " ".join(node.text_content().split())


def parse(path):
    return html.document_fromstring(path.read_text(), parser=html.HTMLParser(huge_tree=True))


def meta(doc, key):
    values = doc.xpath("//meta[@name=$key or @property=$key]/@content", key=key)
    return values[0] if values else ""


def describe(root, fallback):
    for node in root.cssselect("p, li"):
        text = content(node)
        if len(text) > 35:
            return text if len(text) <= 170 else text[:167].rsplit(" ", 1)[0] + "…"
    return fallback


def revision_date(directory):
    return subprocess.check_output(["git", "log", "-1", "--format=%cI"], cwd=directory, text=True).strip()


def language_path(language, path):
    return path if language == "en" else "/" + language + path


class Site:
    def __init__(self, core, inputs, output, date):
        self.output = output
        self.date = date
        self.pages = {}
        self.keys = {}
        self.template = parse(core / "index.html")
        self.apps = self.template.cssselect(".abx-apps")[0]
        self.languages = {}
        self.plugins = {c.get("id") for c in parse(inputs / "abx-plugins/index.html").cssselect(".plugin-card[id]")}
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
        url = urlsplit(urljoin(source, raw))
        fragment = unquote(url.fragment)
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
            if url.path.startswith(("/dev/", "/" + self.version + "/")):
                return "/docs" + url.path + ("#" + url.fragment if url.fragment else "")
        if url.hostname not in HOSTS:
            return raw
        prefix = HOSTS[url.hostname]
        relative = re.sub(r"(^|/)index\.html$", r"\1", url.path.lstrip("/"))
        # Localized product URLs used to live at the root of each subdomain.
        first, _, rest = relative.partition("/")
        if first in self.languages.get(prefix, [])[1:] and (not rest or prefix == "/"):
            lang, relative = first, rest
        path = prefix + relative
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
        if path == "/" and fragment in {"input-formats", "output-formats", "archive-layout"}:
            return {
                "input-formats": "/reference/input-sources/",
                "output-formats": "/reference/output-types/",
                "archive-layout": "/reference/data-layout/",
            }[fragment]
        if path == "/tools/abxpkg/" and fragment in ("providers", "global-env", "resources"):
            path += "providers/"
        if lang in self.languages.get(path, []):
            path = language_path(lang, path)
        return url._replace(scheme="", netloc="", path=path).geturl()

    def write(self, doc, path, source, date, *, title=None, description=None, image=None, language="en", article=False):
        dest = language_path(language, path)
        if dest in self.pages:
            raise ValueError("Duplicate page " + dest)
        self.pages[dest] = date[:10]
        canonical = HOME + dest
        head = doc.find("head")
        if not title:
            title = content(head.find("title"))
        description = description or meta(doc, "description") or describe(doc.find("body"), title)
        image = image or meta(doc, "og:image") or "/assets/social-card.png"
        image = urljoin(HOME, self.link(image, source, language, set()))
        if image.startswith(HOME + "/") and not (self.output / urlsplit(image).path.lstrip("/")).is_file():
            image = HOME + "/assets/social-card.png"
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
            routes = [
                ("Features", "/features/"),
                ("Use cases", "/use-cases/"),
                ("Configuration", "/configuration/"),
                ("Inputs and outputs", "/inputs-and-outputs/"),
                ("Layout & security", "/layout-security/"),
                ("Background", "/background/"),
            ] + routes
        if path == "/apps/Extension/":
            routes = [
                (browser.title(), path + browser + "/")
                for browser in ("chrome", "firefox", "safari", "brave", "edge", "features", "privacy")
            ] + routes
        if path == "/agent/":
            routes = [(label, path + label.lower() + "/") for label in ("MCP", "Skill", "README")] + routes
        for footer in doc.cssselect(".abx-footer-bottom"):
            nav = E.p()
            for label, route in routes:
                if len(nav):
                    nav[-1].tail = " · "
                nav.append(E.a(label, href=HOME + route))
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
                if "/site-base/" in raw and not raw.startswith("https:"):
                    el.set(key, "/site-base/" + raw.split("/site-base/")[-1])
                else:
                    el.set(key, self.link(raw, source, language, ids))
            if el.get("srcset") and "data:" not in el.get("srcset"):
                el.set(
                    "srcset",
                    ", ".join(
                        self.link(part.strip().split()[0], source, language, ids) + " " + " ".join(part.split()[1:])
                        for part in el.get("srcset").split(",")
                        if part.strip()
                    ),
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
        for img in doc.xpath('//img[starts-with(@src, "/screenshots/")]'):
            # Older manuals reference retired capture recipes. Keep their text
            # and original headings, without publishing a broken image.
            if not (self.output / urlsplit(img.get("src")).path[1:]).is_file() and path.startswith(("/docs/", "/guide/")):
                img.drop_tree()
        doc.set("lang", language)
        if language == "ar":
            doc.set("dir", "rtl")
        head.append(E.title(title))
        head.append(E.link(rel="canonical", href=canonical))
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
            "og:image:alt": title,
            "og:url": canonical,
            "twitter:card": "summary_large_image",
            "twitter:site": "@ArchiveBoxApp",
            "twitter:title": title,
            "twitter:description": description,
            "twitter:image": image,
            "twitter:image:alt": title,
        }
        for key, value in tags.items():
            head.append(E.meta({"property" if key.startswith("og:") else "name": key, "content": value}))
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
        head.append(
            E.script(
                json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False).replace("<", "\\u003c"),
                type="application/ld+json",
            )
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
                    title=content(heading) + " · ArchiveBox",
                    description=describe(part.cssselect(".install-panel")[0] if method else part, content(heading)),
                    language=lang,
                    article=True,
                )

    def plugin_pages(self, doc, source, date):
        cards = doc.cssselect(".plugin-card[id]")
        shell = deepcopy(doc)
        for node in shell.cssselect(
            ".hero, .catalog-toolbar, dialog, script:not([src]), .catalog > .ab-container > :not(#plugin-gallery)"
        ):
            node.drop_tree()
        gallery = shell.get_element_by_id("plugin-gallery")
        gallery.clear()
        gallery.tag = "article"
        gallery.set("id", "plugin-gallery")
        shell.find("head").append(
            E.style(
                ".run-tab-panel{display:block}.plugin-body{overflow-wrap:anywhere}.config-table-wrap{overflow:auto}.config-table{min-width:540px}.run-tabs h3{padding:10px 14px;font-size:16px}.plugin-body :target{scroll-margin-top:90px;background:#fff1d4}"
            )
        )
        for card in cards:
            for img in card.xpath('.//img[@data-screenshot-src or @class="plugin-card__screenshot"]'):
                url = img.get("data-screenshot-src", img.get("src", ""))
                if url.startswith(HOME + "/screenshots/") and not (self.output / urlsplit(url).path[1:]).is_file():
                    (img.getparent() if img.getparent().tag == "a" else img).drop_tree()
            path = "/plugins/" + card.get("id") + "/"
            title = content(card.cssselect("h2")[0])
            detail = deepcopy(shell)
            article = detail.get_element_by_id("plugin-gallery")
            body = deepcopy(card.cssselect(".plugin-body")[0])
            intro = body.cssselect(".plugin-modal-description")[0]
            intro.attrib.pop("hidden", None)
            body.cssselect(".plugin-source")[0].attrib.pop("hidden", None)
            article.append(E.h1(title))
            intro.set("id", "description")
            article.append(body)
            # The list lazily opens a dialog. A standalone page must work before
            # any JS executes, including both commands and all key fragments.
            for bar in body.cssselect(".run-tabs-bar"):
                for button in bar.cssselect("button"):
                    panel = body.cssselect('[data-run-panel="' + button.get("data-run-tab") + '"]')[0]
                    panel.addprevious(E.h3(content(button)))
                bar.drop_tree()
            for group in body.cssselect(".plugin-screenshots"):
                group.set("id", "screenshots")
            for image in body.cssselect("img[data-screenshot-src]"):
                image.set("src", image.attrib.pop("data-screenshot-src"))
            for table in body.cssselect(".config-table"):
                table.set("id", "configuration")
                for code in table.cssselect("tr td:first-child > code:first-child"):
                    key = content(code)
                    code.getparent().getparent().set("id", key)
                    self.keys.setdefault(key, []).append(card.get("id"))
            images = body.cssselect(".plugin-screenshots img[src]")
            self.write(
                detail,
                path,
                source,
                date,
                title=title + " · ArchiveBox",
                description=content(intro),
                image=images[0].get("src") if images else None,
                article=True,
            )
            # Keep modal browsing and search intact while exposing a real link.
            slug = card.cssselect(".plugin-slug code")[0]
            slug.getparent().replace(slug, E.a(E.code(card.get("id")), href=HOME + path))
        doc.find("body").append(
            E.script("document.querySelectorAll('.plugin-slug a').forEach(a=>a.addEventListener('click',e=>e.stopPropagation()))")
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
            if prefix == "/" and path not in ("/", "/screenshots/"):
                continue
            if (prefix == "/live/" and relative in ("runtime/", "server/")) or (prefix == "/tools/abxpkg/" and relative == "vm/"):
                shutil.copyfile(page, target / relative / "index.html")
                continue
            doc = parse(page)
            if relative == "screenshots/":
                captions(doc, target, prefix)
            if path == "/":
                self.sections(doc, lang, date)
                for anchor in doc.cssselect("header .abx-nav > a, footer a"):
                    key = anchor.get("href", "").partition("#")[2]
                    if key in SECTIONS:
                        anchor.set("href", HOME + language_path(lang, "/" + key + "/"))
            if path == "/plugins/":
                self.plugin_pages(doc, src + "/", date)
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
            ids[path] = set(doc.xpath("//@id | //a/@name"))
            for ref in doc.xpath('//@href | //@src | //@poster | //@data-screenshot-src | //meta[@property="og:image"]/@content'):
                if ref.startswith(("data:", "javascript:")):
                    continue
                url = urlsplit(urljoin(HOME + path, ref))
                if url.hostname == "archivebox.io":
                    links.setdefault((unquote(url.path), unquote(url.fragment)), path)
        for (target, fragment), source in links.items():
            if not (self.output / target.lstrip("/")).exists():
                raise ValueError(f"{source} links to missing {target}")
            if fragment and target in ids and fragment not in ids[target]:
                raise ValueError(f"{source} links to missing {target}#{fragment}")
        print(f"Verified {len(links)} local destinations")

    def finish(self):
        sitemap = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
        for path, date in sorted(self.pages.items()):
            url = ET.SubElement(sitemap, "url")
            ET.SubElement(url, "loc").text = HOME + path
            ET.SubElement(url, "lastmod").text = date
        ET.indent(sitemap)
        ET.ElementTree(sitemap).write(self.output / "sitemap.xml", encoding="utf-8", xml_declaration=True)
        (self.output / "robots.txt").write_text("User-agent: *\nAllow: /\n\nSitemap: " + HOME + "/sitemap.xml\n")
        # The existing comparison is filed under Webrecorder's product name.
        # A dedicated Markdown comparison takes precedence if one is added.
        webrecorder = self.output / "compare/WebRecorder-vs-ArchiveBox"
        if not webrecorder.exists():
            webrecorder.mkdir()
            path = "/compare/Browsertrix-vs-ArchiveBox/"
            (webrecorder / "index.html").write_text(
                f'<!doctype html><title>Browsertrix vs ArchiveBox</title><link rel="canonical" href="{HOME + path}"><meta http-equiv="refresh" content="0;url={path}"><a href="{path}">Browsertrix vs ArchiveBox</a>'
            )
        # A single Apple site serves both platforms. Keep macOS bookmarks pointing
        # to ServerApp without adding a second indexed copy of the Apple page.
        for route in ("ios", "android", "windows", "extension", "electron", "macos"):
            name = {"ios": "iOS", "macos": "iOS"}.get(route, route.title())
            path = "/apps/" + name + "/"
            alias = self.output / "app" / route
            alias.mkdir(parents=True, exist_ok=True)
            anchor = "#archivebox-serverapp" if route == "macos" else ""
            (alias / "index.html").write_text(
                f'<!doctype html><title>ArchiveBox</title><link rel="canonical" href="{HOME + path}"><script>location.replace("{path}"+location.search+(location.hash||"{anchor}"))</script><a href="{path + anchor}">ArchiveBox</a>'
            )
        for lang in self.languages["/apps/iOS/"]:
            path = language_path(lang, "/apps/iOS/")
            alias = self.output / language_path(lang, "/apps/macOS/").lstrip("/")
            alias.mkdir(parents=True, exist_ok=True)
            (alias / "index.html").write_text(
                f'<!doctype html><html lang="{lang}"><head><title>ArchiveBox.app</title><link rel="canonical" href="{HOME + path}"><script>location.replace("{path}"+location.search+(location.hash||"#archivebox-serverapp"))</script><noscript><meta http-equiv="refresh" content="0;url={path}#archivebox-serverapp"></noscript></head><body><a href="{path}#archivebox-serverapp">ArchiveBox.app</a></body></html>'
            )
        self.verify()
        print(f"Built {len(self.pages)} pages, {len(self.plugins)} plugins, {len(self.platforms)} chat platforms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("core", "inputs", "archivebox", "wiki", "abxbus", "community", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--sphinx", type=Path)
    parser.add_argument("--readmes", type=Path, required=True)
    parser.add_argument("--stable", type=Path)
    parser.add_argument("--version", default="v0.9.77")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    register(args.wiki)
    site = Site(args.core, args.inputs, args.output, revision_date(args.archivebox))
    site.version = args.version
    site.mount(args.core, "archivebox.io", "/")
    for domain, (repo, prefix) in SITES.items():
        site.mount(args.inputs / repo, domain + ".archivebox.io", prefix)
    shutil.copyfile(HERE / "language.js", args.output / "language.js")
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
        for page in source.rglob("*.html"):
            relative = page.relative_to(source).as_posix()
            doc = parse(page)
            path = prefix + relative.removesuffix("index.html") if page.name == "index.html" else prefix + relative
            site.write(doc, path, HOME + prefix + relative, publish_date, article=True)
    site.finish()
