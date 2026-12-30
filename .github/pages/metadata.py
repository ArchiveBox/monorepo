"""Page descriptions and contextual links for the assembled ArchiveBox site."""

from filecmp import cmp
import json
import re
import shutil
from urllib.parse import unquote, urlsplit

from lxml.builder import E
from PIL import Image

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
    for field in ("title", "description", "image", "image:alt"):
        values = head.xpath("meta[@property=$og or @name=$twitter]/@content", og="og:" + field, twitter="twitter:" + field)
        if len(values) != 2 or not values[0] or values[0] != values[1]:
            raise ValueError(f"Inconsistent {field} preview on {url}")
    for field in ("width", "height", "type"):
        if not head.xpath("meta[@property=$key and @content!='']", key="og:image:" + field):
            raise ValueError(f"Missing image {field} on {url}")
    return page
