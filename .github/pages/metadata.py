"""Page descriptions and contextual links for the assembled ArchiveBox site."""

from filecmp import cmp
import json
import re
import shutil
from urllib.parse import unquote, urlsplit

from lxml.builder import E
from PIL import Image

# Page headings often double as marketing copy. Use the topic for the tab
# and search result without changing the heading, its anchor or the sidebar.
TITLES = {
    "/ar/apps/Android/": "Android - تطبيق أرشفة الويب",
    "/ar/apps/Electron/": "تطبيق سطح المكتب لأنظمة Windows وLinux وMac",
    "/ar/apps/iOS/": "iOS وmacOS لأجهزة iPhone وiPad وMac",
    "/es/apps/Android/": "Android - Aplicación de archivo web",
    "/es/apps/Electron/": "Aplicación de escritorio para Windows, Linux y Mac",
    "/es/apps/iOS/": "iOS y macOS para iPhone, iPad y Mac",
    "/fr/apps/Android/": "Android - Application d’archivage web",
    "/fr/apps/Electron/": "Application de bureau pour Windows, Linux et Mac",
    "/fr/apps/iOS/": "iOS et macOS pour iPhone, iPad et Mac",
    "/ru/apps/Android/": "Android - Приложение для архивации сайтов",
    "/ru/apps/Electron/": "Настольное приложение для Windows, Linux и Mac",
    "/ru/apps/iOS/": "iOS и macOS для iPhone, iPad и Mac",
    "/zh/apps/Android/": "Android 网页存档应用",
    "/zh/apps/Electron/": "桌面应用 - Windows、Linux 和 Mac",
    "/zh/apps/Extension/": "浏览器扩展",
    "/zh/apps/iOS/": "iOS 和 macOS 应用 - iPhone、iPad 和 Mac",
    "/apps/": "Apps and browser extensions",
    "/apps/Android/": "Android app - Save web pages from your phone",
    "/apps/Electron/": "Desktop app for Windows, Linux and Mac",
    "/apps/iOS/": "iOS and macOS apps for iPhone, iPad and Mac",
    "/apps/Windows/": "Windows app",
    "/apps/Extension/": "Browser extension - Save tabs and bookmarks",
    "/apps/Extension/privacy/": "Privacy policy for the browser extension",
    "/apps/Android/screenshots/": "Android app screenshots",
    "/apps/Electron/screenshots/": "Desktop app screenshots",
    "/apps/iOS/screenshots/": "iOS and macOS app screenshots",
    "/apps/Windows/screenshots/": "Windows app screenshots",
    "/apps/Extension/screenshots/": "Browser extension screenshots",
    "/agent/": "Agent - AI and chat bots for your web archive",
    "/agent/mcp/": "MCP server",
    "/agent/readme/": "Chat bot setup",
    "/agent/skill/": "Skill for AI agents",
    "/background/": "Background and motivation",
    "/compare/": "Compare ArchiveBox with other web archiving tools",
    "/configuration/": "Configuration options and plugins",
    "/docs/": "Documentation - Installation, guides and API reference",
    "/features/": "Features - Capture, search and export web pages",
    "/guide/": "Guides to web archiving",
    "/guide/cookies-and-sessions/": "Cookies and sessions - Set up a Chromium profile",
    "/guide/install/": "Installation guide",
    "/guide/docker/": "Docker setup guide",
    "/guide/quickstart/": "Quickstart - Create your first web archive",
    "/inputs-and-outputs/": "Inputs and outputs - Import sources and archive formats",
    "/install/": "Install ArchiveBox",
    "/install/apt/": "apt installation on Debian and Ubuntu",
    "/install/brew/": "Homebrew installation",
    "/install/docker/": "Docker Compose installation",
    "/install/hosted/": "Cloud hosting",
    "/install/pip/": "pip and uv installation",
    "/layout-security/": "Disk layout, export and security",
    "/live/": "Live demos",
    "/plugins/": "Plugins - Web archiving tools and extractors",
    "/reference/": "Reference - Commands, configuration and APIs",
    "/reference/configuration/": "Configuration reference",
    "/reference/web-ui/": "Web UI guide",
    "/screenshots/": "Screenshots of the web interface",
    "/tools/": "Tools for web archiving and development",
    "/tools/abx-dl/": "abx-dl - Download web pages from the command line",
    "/tools/abxbus/": "abxbus - Event bus documentation",
    "/tools/abxpkg/": "abxpkg - Package manager CLI and Python API",
    "/tools/abxpkg/providers/": "Package providers · abxpkg",
    "/tools/archivebox-js/": "archivebox-js - Capture WACZ archives in the browser",
    "/tools/archivebox-proxy/": "Proxy - Cache and share HTTP responses",
    "/tools/archivebox-wacz-replay/": "WACZ and WARC viewer",
    "/tools/githubusers/": "GitHub contribution dashboards",
    "/tools/rclone/": "rclone",
    "/tools/zfs/": "OpenZFS performance improvements",
    "/use-cases/": "Use cases for web archiving",
}


def documentation_topic(title):
    # The wiki and both Sphinx editions reuse the same headings.
    title = title.removeprefix("ArchiveBox ").removeprefix("⚡ ")
    if title.startswith("Setting up "):
        return title.removeprefix("Setting up ") + " setup"
    if title.startswith("v0.9.x:"):
        return "Release notes for v0.9.x"
    return {
        "plugin URLs": "Plugin URLs",
        "Archiving URLs from Google Sheets": "Google Sheets - Archive URLs from a spreadsheet",
        "Archive pages when they change": "Change detection - Archive pages when they change",
    }.get(title, title)


def page_title(title):
    return title if "ArchiveBox" in title else title + " | ArchiveBox"


# Listings and short navigation paragraphs rarely describe the page itself.
DESCRIPTIONS = {
    "/apps/": "Find ArchiveBox apps for Android, iOS, macOS, Windows, and Linux, plus browser extensions for saving tabs and bookmarks.",
    "/tools/": "Explore ArchiveBox tools for downloading web pages, managing binary dependencies, replaying archives, and building applications.",
    "/docs/": "Browse ArchiveBox documentation, from installation and configuration to the Python API and versioned developer manuals.",
    "/guide/": "Follow ArchiveBox guides to set up a server, import bookmarks, schedule captures, search saved pages, and manage storage.",
    "/reference/": "Look up ArchiveBox commands, configuration options, supported inputs and outputs, the REST API, and the archive data layout.",
    "/guide/upgrading-or-merging-archives/": "Find instructions for upgrading ArchiveBox, merging collections, and troubleshooting database problems.",
    "/guide/install/": "Install the self-hosted ArchiveBox server with Docker or a package manager. Check system requirements and choose a setup for your machine.",
    "/guide/quickstart/": "Create your first ArchiveBox collection, start the server, and add URLs to save and browse your first snapshots.",
    "/guide/docker/": "Run ArchiveBox with Docker Compose. Configure persistent storage, start the web interface, and run commands in the container.",
    "/guide/search-setup/": "Configure search in ArchiveBox and choose how to index and search the text of saved pages.",
    "/reference/cli/": "Use the ArchiveBox command line to manage a collection, add URLs, run captures, and start the web server.",
    "/reference/webhooks/": "Send HTTP requests from ArchiveBox when events occur and include snapshot URLs, tags, and event details in the request.",
    "/agent/chat-bots/": "Connect ArchiveBox to chat services to archive links from conversations. Browse supported providers, setup instructions, and screenshots.",
    "/community/": "Find ArchiveBox discussions, web archiving projects, community groups, and organizations working on digital preservation.",
}

# Limit matches to unambiguous phrases. Project documentation and source
# repositories serve different purposes, even when the tools share a name.
LINKS = {
    "ArchiveBox Query Language": "/reference/archivebox-query-language/",
    "ArchiveBox REST API": "/reference/rest-api/",
    "ArchiveBox CLI": "/reference/cli/",
    "ArchiveBox Web UI": "/reference/web-ui/",
    "ArchiveBox server": "/guide/quickstart/",
    "ArchiveBox configuration": "/reference/configuration/",
    "ArchiveBox collection": "/reference/data-layout/",
    "ArchiveBox Browser Extension": "/apps/Extension/",
    "ArchiveBox Plugin Specification": "/reference/archivebox-plugin-specification/",
    "ArchiveBox plugins": "/plugins/",
    "ArchiveBox Live": "/live/",
    "Chrome profile setup": "/guide/cookies-and-sessions/",
    "Scheduled Archiving": "/guide/scheduled-archiving/",
    "Docker Compose": "/guide/docker/",
    "abx-dl": "/tools/abx-dl/",
    "abxpkg": "/tools/abxpkg/",
    "abxbus": "/tools/abxbus/",
    "Tailscale": "/guide/tailscale/",
    "ArchiveWeb.page": "/plugins/archivewebpage/",
    "Google Chrome": "https://www.google.com/chrome/",
    "Cloudflare": "https://www.cloudflare.com/",
    "Internet Archive": "https://archive.org/",
    "Wayback Machine": "https://web.archive.org/",
    "Webrecorder": "https://webrecorder.net/",
    "Browsertrix": "https://github.com/webrecorder/browsertrix",
    "SingleFile": "https://github.com/gildas-lormeau/SingleFile",
    "yt-dlp": "https://github.com/yt-dlp/yt-dlp",
    "Mozilla Readability": "https://github.com/mozilla/readability",
    "Playwright": "https://github.com/microsoft/playwright",
    "Django": "https://www.djangoproject.com/",
    "PostgreSQL": "https://www.postgresql.org/",
    "SQLite": "https://sqlite.org/",
    "Homebrew": "https://brew.sh/",
    "OpenZFS": "https://openzfs.org/wiki/Main_Page",
}
PHRASES = re.compile(r"(?<![\w./@-])(" + "|".join(map(re.escape, LINKS)) + r")(?![\w/-]|\.\w)")


def crosslink(doc, path):
    # Work on prose alone. Rewriting HTML strings can corrupt authored links,
    # examples, embedded data, and the command lines readers copy.
    seen = {path, *doc.xpath('//main//a[not(ancestor::aside)]/@href | //*[@itemprop="articleBody"]//a/@href', smart_strings=False)}
    paragraphs = doc.xpath('//main//p | //*[@itemprop="articleBody"]//p')
    for paragraph in paragraphs:
        if paragraph.xpath("ancestor::aside|ancestor::nav|ancestor::a|ancestor::footer|ancestor::details|ancestor::table"):
            continue
        for node in paragraph.xpath("text()|strong/text()|em/text()"):
            parent = node.getparent()
            previous = parent if node.is_tail else None
            start = 0
            for match in PHRASES.finditer(node):
                target = LINKS[match[0]]
                if target in seen:
                    continue
                seen.add(target)
                link = E.a(match[0], href=target)
                if previous is None:
                    parent.text = node[start:match.start()]
                    parent.insert(0, link)
                else:
                    previous.tail = node[start:match.start()]
                    previous.addnext(link)
                start = match.end()
                link.tail = node[start:]
                previous = link


def social_image(output, home, image):
    # Source pages can nominate a favicon, SVG or a retired screenshot.
    # Publish the dimensions of the actual raster file the crawler receives.
    for url in (image, home + "/assets/social-card.png"):
        asset = output / unquote(urlsplit(url).path.lstrip("/"))
        if url.startswith(home + "/") and asset.is_file() and asset.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            with Image.open(asset) as photo:
                if min(photo.size) >= 200:
                    # Pages infers Content-Type from the suffix. A JPEG uploaded
                    # as PNG needs a correctly served URL for strict preview clients.
                    if Image.registered_extensions().get(asset.suffix.lower()) != photo.format:
                        corrected = asset.with_suffix("." + photo.format.lower())
                        if corrected.exists() and not cmp(asset, corrected, shallow=False):
                            raise ValueError(f"Conflicting image paths for {url}")
                        shutil.copyfile(asset, corrected)
                        url = home + "/" + corrected.relative_to(output).as_posix()
                    return url, str(photo.width), str(photo.height), photo.get_format_mimetype()
    raise ValueError("Missing ArchiveBox social card")


def verify_metadata(doc, url):
    """Check the final output after link resolution and bookmark routing."""
    head = doc.find("head")
    scripts = head.xpath('script[@type="application/ld+json"]/text()')
    if len(scripts) != 1 or len(head.findall("title")) != 1 or len(head.xpath('meta[@name="viewport"]')) != 1:
        raise ValueError("Expected one title, viewport and JSON-LD graph on " + url)
    if len(doc.xpath('//main|//*[@role="main"]')) != 1 or len(doc.xpath("//h1")) != 1:
        raise ValueError("Expected one main landmark and page heading on " + url)
    graph = json.loads(scripts[0])["@graph"]
    page, = [node for node in graph if node.get("@id") == url]
    title = head.findtext("title")
    if title.count("ArchiveBox") != 1 or page["name"] != title or head.xpath('meta[@property="og:title"]/@content') != [title]:
        raise ValueError(f"Missing, repeated or inconsistent ArchiveBox title on {url}: {title}")
    for field in ("title", "description", "image", "image:alt"):
        values = head.xpath("meta[@property=$og or @name=$twitter]/@content", og="og:" + field, twitter="twitter:" + field)
        if len(values) != 2 or not values[0] or values[0] != values[1]:
            raise ValueError(f"Inconsistent {field} preview on {url}")
    for field in ("width", "height", "type"):
        if not head.xpath("meta[@property=$key and @content!='']", key="og:image:" + field):
            raise ValueError(f"Missing image {field} on {url}")
    return page
