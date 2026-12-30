"""Static Markdown representations of the assembled archivebox.io pages."""

import hashlib
import json
import shutil
from urllib.parse import urljoin, urlsplit

from html_to_markdown import ConversionOptions, InlineDataMedia, convert
from lxml import html
import yaml


def publish_skill(source, output, home):
    # The rendered manual omits YAML front matter. Discovery clients need the
    # original installable skill and a digest of exactly the bytes they fetch.
    data = source.read_bytes()
    fields = yaml.safe_load(data.decode().split("---", 2)[1])
    path = output / ".well-known/agent-skills/archivebox/SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    index = {
        "$schema": "https://schemas.agentskills.io/discovery/0.2.0/schema.json",
        "skills": [{
            "name": fields["name"],
            "description": fields["description"],
            "type": "skill-md",
            "url": "/" + path.relative_to(output).as_posix(),
            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        }],
    }
    (path.parent.parent / "index.json").write_text(json.dumps(index, indent=2) + "\n")

    # Both discovery formats must resolve to the very same installable skill.
    # The MCP server runs locally, so it has no public remote to advertise.
    skill = index["skills"][0]
    domain = urlsplit(home).hostname
    catalog = {
        "specVersion": "0.9",
        "host": {
            "displayName": "ArchiveBox",
            "identifier": domain,
            "documentationUrl": home + "/docs/",
            "logoUrl": home + "/assets/icon.png",
        },
        "entries": [{
            "identifier": f"urn:air:{domain}:{skill['name']}:skill",
            "displayName": "ArchiveBox",
            "description": skill["description"],
            "type": "application/agent-skills+md",
            "url": home + skill["url"],
            "representativeQueries": [
                "How do I import my bookmarks into ArchiveBox?",
                "How do I schedule recurring crawls with ArchiveBox?",
            ],
        }],
    }
    (output / ".well-known/ai-catalog.json").write_text(json.dumps(catalog, indent=2) + "\n")

    # RFC 9727 anchors identify the deployed API. Only the demo serves a live
    # OpenAPI document. The main domain hosts the self-hosting instructions.
    api = "https://demo.archivebox.io/api/v1/"
    catalog = {"linkset": [{
        "anchor": api,
        "service-desc": [{"href": api + "openapi.json", "type": "application/json"}],
        "service-doc": [
            {"href": api + "docs", "type": "text/html"},
            {"href": home + "/reference/rest-api/index.md", "type": "text/markdown"},
        ],
    }]}
    (output / ".well-known/api-catalog").write_text(json.dumps(catalog, indent=2) + "\n")


def render(doc, home, path, pages):
    # Wait for wiki link repairs and generated sections. The original source
    # alone doesn't describe the page users actually see at this URL.
    articles = doc.cssselect('main.manual > article, [itemprop="articleBody"]')
    body = articles[0] if articles else doc.find(".//main")
    for node in body.cssselect("script, style, svg, button, form, .abx-markdown, .headerlink, .breadcrumbs, .abx-marquee, .loading, img[alt=''][height]"):
        node.drop_tree()
    for node in body.cssselect("h1 .hero-subline"):
        node.text = " " + node.text
    # The gallery and catalog headings live in the header or navigation,
    # both of which are omitted when extracting the article.
    heading = doc.find(".//h1")
    if body.find(".//h1") is None or heading.xpath("ancestor::nav"):
        body.insert(0, heading)
    # Normalize the wiki, diagram and Sphinx language hints before conversion.
    for pre in body.iter("pre"):
        language = pre.get("lang")
        if "mermaid" in pre.classes:
            language = "mermaid"
        elif "highlight" in pre.getparent().classes:
            wrapper = pre.getparent().getparent()
            language = next((c.removeprefix("highlight-") for c in wrapper.classes if c.startswith("highlight-")), None)
        if language:
            pre.set("class", "language-" + language)
    for badge in body.cssselect('img[src^="https://img.shields.io/"]'):
        # Badge URLs can include entire embedded icons. Preserve the link label.
        badge.tag = "span"
        badge.text = badge.get("alt")
    for link in body.iter("a"):
        href = link.get("href")
        if not href:
            continue
        url = urlsplit(urljoin(home + path, href))
        # Only HTML guarantees the original fragment IDs, especially Sphinx
        # symbols. Other internal links can go straight to static Markdown.
        if url.hostname == urlsplit(home).hostname and not url.fragment and not url.query and url.path in pages:
            link.set("href", home + pages[url.path] + "index.md")
    options = ConversionOptions(base_url=home + path, extract_metadata=False, inline_data_media=InlineDataMedia.ALT_TEXT_ONLY)
    text = convert(html.tostring(body, encoding="unicode"), options).content.strip()
    # Interactive search and demo pages only have a heading before JS runs.
    if text.startswith("# ") and "\n" not in text:
        description = doc.xpath('//meta[@name="description"]/@content')[0]
        text += f"\n\n[{description}]({home}{path})"
    return text + "\n"


def publish_markdown(output, pages, aliases, home):
    # Keep the entry point small. Versioned manuals, plugin lists and other
    # detailed indexes are themselves Markdown pages with links to their children.
    titles = {}
    with (output / "llms-full.txt").open("w") as full:
        for path in sorted(pages):
            # Direct requests for translated .md paths also get the English
            # content. Copy it after rendering so order never matters.
            if path != pages[path]:
                aliases[path] = pages[path]
                continue
            directory = output / path.lstrip("/")
            doc = html.document_fromstring((directory / "index.html").read_text(), parser=html.HTMLParser(huge_tree=True))
            text = render(doc, home, path, pages)
            if not text.strip():
                raise ValueError("Empty Markdown for " + path)
            (directory / "index.md").write_text(text)
            if path != "/":
                directory.with_name(directory.name + ".md").write_text(text)
            titles[path] = " ".join(doc.find("head/title").text.split()).removesuffix(" · ArchiveBox")
            # Keep different releases and translations out of the same context.
            if path == "/docs/" or not path.startswith("/docs/"):
                full.write(f"{home}{path}\n\n{text}\n---\n\n")

    # A Markdown client won't execute a JavaScript bookmark redirect.
    for old, target in aliases.items():
        source = output / pages[target].lstrip("/") / "index.md"
        if old.endswith("/"):
            shutil.copyfile(source, output / old.lstrip("/") / "index.md")
        shutil.copyfile(source, output / (old.strip("/") + ".md"))

    with (output / "llms.txt").open("w") as index:
        index.write(f"# ArchiveBox\n\n> {titles['/']}\n\n")
        for prefix in ("/docs/", "/guide/", "/reference/", "/agent/", "/tools/", "/apps/", "/"):
            index.write(f"## {titles[prefix]}\n\n")
            for path, title in titles.items():
                if path == prefix or not path.startswith(prefix) or "/" in path[len(prefix):].rstrip("/"):
                    continue
                index.write(f"- [{title}]({home}{path}index.md)\n")
            if prefix == "/agent/":
                index.write(f"- [SKILL.md]({home}/.well-known/agent-skills/archivebox/SKILL.md)\n")
                index.write(f"- [AI Catalog]({home}/.well-known/ai-catalog.json)\n")
                index.write(f"- [API Catalog]({home}/.well-known/api-catalog)\n")
            index.write("\n")
        index.write(f"- [llms-full.txt]({home}/llms-full.txt)\n")
