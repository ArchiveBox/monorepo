"""Collect static output from the existing, independently verified Pages builds."""

import hashlib
import json
import re
import shutil
import sys
import tempfile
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
    # The archivebox_public_pages redirects send visitors to the assembled
    # site. Request the original file bytes so the build can verify SHA256SUMS
    # without following a redirect back to its own previous output.
    return subprocess.check_output([
        "curl", "--fail", "--silent", "--show-error", "--proto", "=https", "--max-time", "120",
        "--header", "Accept: application/octet-stream", url,
    ])


def inventory(host):
    repo, _ = SITES[host]
    # Keep the publishing origins separate from the canonical public URLs.
    base = f"https://{host}.archivebox.io/"
    try:
        files = {}
        for line in fetch(base + "SHA256SUMS").decode().splitlines():
            digest, name = line.split("  ./", 1)
            if not re.fullmatch("[a-f0-9]{64}", digest) or any(part.startswith(".") or not part for part in name.split("/")):
                raise ValueError(f"Invalid inventory for {repo}")
            files[name] = digest
        if "index.html" not in files:
            raise ValueError(f"Missing index for {repo}")
    except (ValueError, subprocess.CalledProcessError) as error:
        # The cache is restored after discovery, once the cache key is known.
        print(f"::warning::Could not read {repo} inventory: {error}", flush=True)
        return repo, (base, {})
    return repo, (base, files)


def inventories():
    with ThreadPoolExecutor(6) as pool:
        # The plugin generator uses the same checkout as the detail pages.
        return dict(pool.map(inventory, (host for host in SITES if host != "plugins")))


def download(root, cache, sources):
    previous = cache / "sources.json"
    verified = json.loads(previous.read_text()) if previous.is_file() else {}

    def copy_file(item):
        repo, origin, directory, name, digest = item
        cached = cache / digest
        data = cached.read_bytes() if cached.is_file() else fetch(origin + quote(name))
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Checksum mismatch for {repo}/{name}")
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    # Each app deploys independently. A redeploy between SHA256SUMS and the
    # last download invalidates that entire app, including any new filenames.
    def stage(repo, base, files):
        if not files:
            raise ValueError(f"Missing inventory for {repo}")
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            directory = Path(tmp) / repo
            with ThreadPoolExecutor(5) as pool:
                list(pool.map(copy_file, ((repo, base, directory, n, d) for n, d in files.items())))
            directory.rename(root / repo)

    current = set()
    cache.mkdir(exist_ok=True)
    for repo, (base, files) in sources.items():
        try:
            stage(repo, base, files)
        except (ValueError, subprocess.CalledProcessError) as error:
            if repo not in verified or verified[repo][0] != base:
                raise
            print(f"::warning::Using previous verified {repo} site: {error}", flush=True)
            files = verified[repo][1]
            stage(repo, base, files)
            sources[repo] = (base, files)
        for name, digest in files.items():
            if not (cache / digest).exists():
                shutil.copyfile(root / repo / name, cache / digest)
            current.add(digest)
    previous.write_text(json.dumps(sources, sort_keys=True))
    # Only save current content, so old VM images don't accumulate in Actions cache.
    for path in cache.iterdir():
        if path.is_file() and re.fullmatch("[a-f0-9]{64}", path.name) and path.name not in current:
            path.unlink()


if __name__ == "__main__":
    root = Path(sys.argv[1])
    manifest = root / "sources.json"
    if len(sys.argv) == 2:
        root.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(inventories(), sort_keys=True))
    else:
        download(root, Path(sys.argv[2]), json.loads(manifest.read_text()))
