"""Caption the published galleries without relabelling their capture manifests."""

import json
import posixpath
from urllib.parse import urlsplit, urljoin

from lxml.builder import E

EXTENSION = {
    "chrome-web-store": "ArchiveBox Browser Extension listing in the Chrome Web Store.",
    "firefox-add-ons": "ArchiveBox Browser Extension listing on Firefox Add-ons.",
    "import-bookmarks": "Select browser bookmarks to import into the archive.",
    "saved-urls": "Browse saved URLs, tags and capture status.",
    "export-menu": "Choose an export format for saved URLs and captures.",
    "edit-tags": "Edit the tags on a saved URL.",
    "configuration": "Connect the extension to an ArchiveBox server with an API key.",
    "cookies": "Manage the archiving profile and imported browser cookies.",
    "import-history": "Select pages from browser history for archiving.",
    "snapshot-viewer": "Read an archived MHTML page in the extension.",
    "screenshot-viewer": "View a screenshot from a saved capture.",
    "popup-ai-task": "Enter an archiving task for the AI agent.",
    "popup": "Save the current page with its title and tags.",
    "popup-crawl-menu": "Choose how many levels of links to follow from the current page.",
    "popup-deleted": "Restore a deleted capture or choose another action.",
}


def captions(doc, target, prefix):
    figures = doc.cssselect("main figure")
    if not figures:
        return
    captures = []
    for figure in figures:
        image = figure.find(".//img")
        if image is None:
            continue
        article = next(figure.iterancestors("article"), None)
        screen = figure.get("id") or (article.get("id") if article is not None else None)
        profile = figure.get("data-viewport") or figure.get("data-profile") or figure.get("data-platform", "")
        description = image.get("alt", "")
        if prefix == "/apps/Extension/":
            description = EXTENSION.get(screen, description)
        elif article is not None and prefix != "/":
            paragraphs = article.cssselect("p")
            if paragraphs:
                description = " ".join(paragraphs[0].text_content().split())
        elif prefix == "/apps/iOS/":
            description = (
                "ArchiveBox on "
                + {"macos": "Mac", "iphone": "iPhone", "ipad": "iPad"}.get(profile, profile)
                + " — "
                + description
            )
        if not description:
            raise ValueError(screen)
        if profile and profile not in description.lower() and profile in ("mobile", "tablet", "desktop"):
            description = description.rstrip(".") + " — " + profile
        image.set("alt", description)
        # Retained figures come from the deployed page. Replace every earlier
        # generated label while preserving the original figcaption and controls.
        for label in figure.findall("small[@class='capture-description']"):
            figure.remove(label)
        figure.append(E.small(description, {"class": "capture-description"}))
        # Platform subdirectories distinguish captures with identical filenames.
        filename = posixpath.relpath(urlsplit(urljoin("/screenshots/", image.get("src"))).path, "/screenshots/")
        if not (target / "screenshots" / filename).is_file():
            raise ValueError(f"Missing capture for {prefix}{screen}: {filename}")
        captures.append({"id": screen, "description": description, "file": filename})
    doc.find("head").append(
        E.style(".capture-description{display:block;font:400 13px/1.45 system-ui;margin:6px 0 10px;overflow-wrap:anywhere}")
    )
    (target / "screenshots/screenshots.json").write_text(json.dumps(captures, indent=2, ensure_ascii=False) + "\n")
    if prefix == "/apps/Extension/":
        for button in doc.cssselect("button[data-profile]"):
            button.set("id", button.get("data-profile"))
        doc.find("body").append(
            E.script("""
        // The existing switcher handles visibility. Reuse it for shared profile URLs.
        function showProfile(){
          const profile = document.getElementById(location.hash.slice(1));
          if (profile?.matches('button[data-profile]')) profile.click();
        }
        addEventListener('DOMContentLoaded',showProfile);
        addEventListener('hashchange',showProfile);
        """)
        )
