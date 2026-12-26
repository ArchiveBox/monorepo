"""Collect static output from the existing, independently verified Pages builds."""

import hashlib
import json
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
import subprocess

# One prefix per published tree. Apple ships a single page for iOS and macOS.
SITES = {
    "app": ("ios-archivebox", "/apps/iOS/"),
    "android": ("android-archivebox", "/apps/Android/"),
    "windows": ("archivebox-windows", "/apps/Windows/"),
    "electron": ("electron-archivebox", "/apps/Electron/"),
    "extension": ("archivebox-browser-extension", "/apps/Extension/"),
    "plugins": ("abx-plugins", "/plugins/"),
    "agent": ("archivebox-chat-bot", "/agent/"),
    "abx-dl": ("abx-dl", "/tools/abx-dl/"),
    "abxpkg": ("abxpkg", "/tools/abxpkg/"),
    "live": ("archivebox-unkernel", "/live/"),
}


def fetch(url):
    return subprocess.check_output(["curl", "--fail", "--silent", "--show-error", "--proto", "=https", "--max-time", "120", url])


def inventory(host):
    repo, _ = SITES[host]
    # Keep the publishing origins separate from the canonical public URLs.
    base = f"https://{host}.archivebox.io/"
    files = {}
    for line in fetch(base + "SHA256SUMS").decode().splitlines():
        digest, name = line.split("  ./", 1)
        if not re.fullmatch("[a-f0-9]{64}", digest) or any(part.startswith(".") or not part for part in name.split("/")):
            raise ValueError(line)
        files[name] = digest
    if "index.html" not in files:
        raise ValueError(repo)
    return repo, (base, files)


def download(root, cache, sources):
    def copy_file(item):
        repo, origin, name, digest = item
        target = root / repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        cached = cache / digest
        if cached.is_file():
            data = cached.read_bytes()
        else:
            data = fetch(origin + quote(name))
        # Pages can change during a build. Never publish a mix of two galleries.
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Checksum mismatch for {repo}/{name}")
        target.write_bytes(data)

    jobs = [(repo, base, name, digest) for repo, (base, files) in sources.items() for name, digest in files.items()]
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(copy_file, jobs))
    # Only save current content, so old VM images don't accumulate in Actions cache.
    cache.mkdir(exist_ok=True)
    for repo, _, name, digest in jobs:
        if not (cache / digest).exists():
            shutil.copyfile(root / repo / name, cache / digest)
    current = {job[-1] for job in jobs}
    for path in cache.iterdir():
        if path.is_file() and re.fullmatch("[a-f0-9]{64}", path.name) and path.name not in current:
            path.unlink()


if __name__ == "__main__":
    root = Path(sys.argv[1])
    manifest = root / "sources.json"
    if len(sys.argv) == 2:
        root.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(6) as pool:
            # The plugin generator uses the same checkout as the detail pages.
            sources = dict(pool.map(inventory, (host for host in SITES if host != "plugins")))
        manifest.write_text(json.dumps(sources, sort_keys=True))
    else:
        download(root, Path(sys.argv[2]), json.loads(manifest.read_text()))
