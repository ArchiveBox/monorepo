"""Run both published images against a mounted B2 test directory.

uv run --no-project --with pillow python bin/test_docker_b2.py /mnt/b2 b2:bucket/test URL [URL ...]
Mount the same B2 directory on the Docker host with rclone mount --links.
Response aliases, SQLite search and OpenTimestamps need symlinks. Each run
leaves its captures in the printed test prefix for inspection.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time
from uuid import uuid4

from PIL import Image

DOCKER = ["docker", "run", "--rm", "--read-only", "--tmpfs", "/tmp:exec,mode=1777"]
# Both Dockerfiles declare volumes. Mask unused ones so Docker cannot
# silently give the application a second writable filesystem.
MASKS = ["--tmpfs", "/out:ro", "--tmpfs", "/data:ro"]
OUTPUTS = (
    "title/title.txt",
    "dom/output.html",
    "screenshot/screenshot.png",
    "pdf/output.pdf",
    "singlefile/singlefile.html",
    "hashes/hashes.json",
)


def catalog(image, runtime, excluded=()):
    # Use the installed catalog, including opt-ins. --plugins alone leaves
    # disabled-by-default abx-dl hooks out of the actual execution plan.
    code = """
import json, sys
from abx_dl.catalog import PluginCatalog
if sys.argv[1] == "archivebox":
    import os
    from pathlib import Path
    from abx_plugins.plugins.base.utils import load_required_binary_from_config
    from abx_plugins.plugins.search_backend_word2vec.search import PLUGIN_DIR, index_text, rank, index_root
    # A cold collection must be able to embed and rank with either preset,
    # even when no writable abxpkg cache or package registry is available.
    for name in ("archivebox-word2vec-runtime", "word2vec-weights"):
        binary = load_required_binary_from_config(name, PLUGIN_DIR / "config.json", install=False)
        assert binary.loaded_binprovider.name == "bash"
        assert Path(binary.loaded_abspath).is_relative_to(Path(os.environ["ABXPKG_LIB_DIR"]))
    os.environ["SEARCH_BACKEND_WORD2VEC_ENABLED"] = "True"
    os.environ["DATA_DIR"] = "/tmp/data"
    for model in ("MiniLM", "BrowserVec built-in"):
        os.environ["SEARCH_BACKEND_WORD2VEC_MODEL"] = model
        index_text("archivebox", "ArchiveBox web archiving")
        hit, = rank("ArchiveBox web archiving", None)
        assert hit["id"] == "archivebox" and hit["score"] > 0.99, hit
    assert {p.name for p in index_root().iterdir()} == {"minilm", "browservec", "runtime.lock"}
plugins = PluginCatalog.discover(runtime=sys.argv[1])
# Filter before selecting flags so opt-ins and the expected hooks stay in sync.
plugins = {name: plugin for name, plugin in plugins.items() if name not in sys.argv[2:]}
print(json.dumps({
    "names": list(plugins),
    "flags": [p.enabled_key for p in plugins.values() if p.enabled_key in p.config.properties and
              (p.filter_hooks("Snapshot") or p.filter_hooks("CrawlSetup"))],
    "hooks": [h.name for p in plugins.values() for h in p.filter_hooks("Snapshot")],
}))
"""
    command = [
        *DOCKER,
        *MASKS,
        "--network=none",
        "--user=911:911",
        "-e",
        "UV_CACHE_DIR=/tmp/uv",
        "--entrypoint",
        "/usr/bin/uv",
        image,
    ]
    plugins = json.loads(
        subprocess.check_output([*command, "run", "--no-project", "python", "-c", code, runtime, *excluded])
    )
    volumes = subprocess.check_output(["docker", "image", "inspect", "--format", "{{json .Config.Volumes}}", image])
    assert set(json.loads(volumes) or {}) <= ({"/out", "/data"} if runtime == "archivebox" else {"/out"}), volumes
    return plugins


def capture(runtime, image, plugins, mount, urls, env_file):
    args = [*DOCKER]
    if env_file:
        args.extend(["--env-file", env_file])
    for flag in plugins["flags"]:
        args.extend(["-e", f"{flag}=True"])
    selection = "--plugins=" + ",".join(plugins["names"])
    if runtime == "archivebox":
        args.extend([*MASKS, "-e", "DATA_DIR=/tmp/data", "-e", "PERSONAS_DIR=/tmp/data/personas"])
        args.extend(["-v", f"{mount}:/tmp/data/archive", image])
        # Also catch hooks losing the image runtime path in their child environment.
        command = """
            archivebox init
            archivebox add "$@"
            archivebox status
            test ! -e search_backend_word2vec/install.lock
            test ! -e search_backend_word2vec/packages
        """
        subprocess.run([*args, "bash", "-ec", command, "bash", selection, *urls], check=True)
    else:
        for i, url in enumerate(urls):
            subprocess.run([*args, "-v", f"{mount}/{i}:/out", image, "dl", selection, url], check=True)


def check_snapshot(manifest, runtime, expected, failures):
    records = [json.loads(line) for line in manifest.read_text().splitlines() if line]
    (snapshot,) = (row for row in records if row["type"] == "Snapshot")
    url = snapshot["url"]
    if runtime == "archivebox":
        assert snapshot["status"] == "sealed", snapshot["status"]
    # ArchiveBox also serializes the final results with a path-keyed
    # output_files mapping. Compare both manifest formats by file name.
    results = {row["hook_name"]: row for row in records if row["type"] == "ArchiveResult"}
    missing = set(expected) - results.keys()
    if missing:
        failures.append((runtime, url, "missing hooks", sorted(missing)))
    sizes = {}
    for name, result in results.items():
        status = result["status"]
        if status == "succeeded":
            files = result.get("output_files") or {}
            if isinstance(files, list):
                files = {f["path"]: f for f in files}
            for path, info in files.items():
                sizes[result["plugin"] + "/" + path] = info["size"]
        elif status == "skipped" and result.get("output_str") == "CHROME_ISOLATION=crawl":
            continue
        elif status not in ("noresult", "noresults"):
            failures.append((runtime, url, name, status, str(result.get("output_str"))[:120]))
    for path in OUTPUTS:
        size = (manifest.parent / path).stat().st_size
        assert size > 0 and sizes.get(path) == size, (url, path, sizes.get(path), size)
    with (manifest.parent / "pdf/output.pdf").open("rb") as pdf:
        assert pdf.read(5) == b"%PDF-", url
    with Image.open(manifest.parent / "screenshot/screenshot.png") as image:
        assert image.format == "PNG"
        if all(lo == hi for lo, hi in image.convert("RGB").getextrema()):
            failures.append((runtime, url, "blank screenshot"))
    assert json.loads((manifest.parent / "hashes/hashes.json").read_bytes())["root_hash"]
    print(url, len(results), "snapshot hooks", (manifest.parent / "title/title.txt").read_text().strip())
    return url


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mount", type=Path)
    parser.add_argument("remote")
    parser.add_argument("urls", nargs="+")
    parser.add_argument("--exclude-plugin", action="append", default=[], help="Omit a plugin by name (repeatable)")
    parser.add_argument("--env-file", help="Docker environment file for plugin settings")
    parser.add_argument("--abx-dl", default="archivebox/abx-dl:main-unstable")
    parser.add_argument("--archivebox", default="archivebox/archivebox:dev-unstable")
    args = parser.parse_args()
    assert args.mount.is_absolute()
    remotes = dict(
        line.split()[:2] for line in subprocess.check_output(["rclone", "listremotes", "--long"], text=True).splitlines()
    )
    assert remotes[args.remote.split(":")[0] + ":"] == "b2"
    prefix = f"test-{uuid4().hex}"
    mount = args.mount / prefix
    remote = f"{args.remote.rstrip('/')}/{prefix}"
    print(remote, flush=True)
    images = {"archivebox": args.archivebox, "abx-dl": args.abx_dl}
    if args.exclude_plugin:
        print("Excluded plugins:", ", ".join(args.exclude_plugin), flush=True)
    catalogs = {runtime: catalog(image, runtime, args.exclude_plugin) for runtime, image in images.items()}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [
            pool.submit(capture, runtime, image, catalogs[runtime], mount / runtime, args.urls, args.env_file)
            for runtime, image in images.items()
        ]
        for job in jobs:
            job.result()
    verify(remote, mount, images["abx-dl"], catalogs, args.urls)


def verify(remote, mount, image, catalogs, expected_urls):
    # A partial index.jsonl can already exist on B2 when the last hook exits.
    # Compare the finished bytes on the Docker host with a separate B2 download.
    patterns = {"abx-dl": "abx-dl/*", "archivebox": "archivebox/users/*/snapshots/*/*/*"}
    paths = [f"{pattern}/{path}" for pattern in patterns.values() for path in ("index.jsonl", *OUTPUTS)]
    checksums = subprocess.check_output(
        [
            *DOCKER,
            "--network=none",
            "-v",
            f"{mount}:/out:ro",
            "-w",
            "/out",
            "--entrypoint",
            "bash",
            image,
            "-ec",
            "sha256sum " + " ".join(paths),
        ],
        text=True,
    )
    expected = {path: digest for digest, path in (line.split("  ", 1) for line in checksums.splitlines())}
    assert len(expected) == len(paths) * len(expected_urls)
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        includes = [arg for path in paths for arg in ("--include", f"/{path}")]
        deadline = time.monotonic() + 180
        while True:
            subprocess.run(["rclone", "copy", "--fast-list", *includes, remote, tmp], check=True)
            pending = []
            for path, digest in expected.items():
                if (root / path).is_file():
                    with (root / path).open("rb") as file:
                        if hashlib.file_digest(file, "sha256").hexdigest() == digest:
                            continue
                pending.append(path)
            if not pending:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Missing or different B2 objects in {remote}: {pending}")
            time.sleep(5)
        for runtime, plugins in catalogs.items():
            print(runtime)
            urls = [check_snapshot(p, runtime, plugins["hooks"], failures) for p in root.glob(patterns[runtime] + "/index.jsonl")]
            assert sorted(urls) == sorted(expected_urls), urls
    if failures:
        raise SystemExit("\n".join(map(str, failures)))


if __name__ == "__main__":
    main()
