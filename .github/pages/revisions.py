"""Compare the inputs actually published on archivebox.io with upstream sources."""

import hashlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from readmes import REPOS
from sources import fetch, inventories


def checksums(sites):
    # Gallery redeployments can change assets without changing a Git revision.
    return {repo: hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest() for repo, (_, files) in sites.items() if files}


def record(root, output, release):
    build = json.loads(output.read_text())
    revisions = {repo: json.loads((root / "readmes" / repo / "revision.json").read_text())["sha"] for repo in REPOS}
    for repo, folder in [("monorepo", "monorepo"), ("abx-plugins", "plugins"), ("abxbus", "abxbus")]:
        revisions[repo] = subprocess.check_output(["git", "-C", root / folder, "rev-parse", "HEAD"], text=True).strip()
    # The verified inventory in files can differ from the initial discovery
    # if an upstream deployment changed while it was being downloaded.
    build.update(repositories=revisions, sites=checksums(json.loads((root / "files/sources.json").read_text())), release=release)
    output.write_text(json.dumps(build, indent=2, sort_keys=True) + "\n")


def latest(repo):
    return subprocess.check_output(["gh", "api", f"repos/ArchiveBox/{repo}/commits/HEAD", "--jq", ".sha"], text=True).strip()


def changes(build):
    repos = [*REPOS, "monorepo", "abx-plugins", "abxbus", "ArchiveBox"]
    with ThreadPoolExecutor(5) as pool:
        current = dict(zip(repos, pool.map(latest, repos)))
    previous = {**build.get("repositories", {}), "ArchiveBox": build["revision"]}
    changed = [name for name, sha in current.items() if previous.get(name) != sha]
    for repo, digest in checksums(inventories()).items():
        if build.get("sites", {}).get(repo) != digest:
            changed.append(repo + " Pages")
    release = subprocess.check_output(["gh", "api", "repos/ArchiveBox/ArchiveBox/releases/latest", "--jq", ".tag_name"], text=True).strip()
    if release != build.get("release"):
        changed.append(release)
    return changed


if __name__ == "__main__":
    if len(sys.argv) == 1:
        changed = changes(json.loads(fetch("https://archivebox.io/build.json")))
        print("Changed:", ", ".join(changed) or "none")
        print("changed=" + str(bool(changed)).lower())
    else:
        record(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
