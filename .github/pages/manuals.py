"""Reuse only checked documentation built from the current branch's history."""

import json
import subprocess
import sys
from pathlib import Path

# The ArchiveBox checkout already validates which CI artifacts may be published.
sys.path.insert(0, str(Path(".github/pages").resolve()))
import artifacts


def restore(destination, *, previous=False):
    repo = "ArchiveBox/ArchiveBox"
    workflow = "docs-build.yml"
    # Canceled builds also upload partial trees for debugging. Select successful
    # workflow runs first, and exclude PRs, forks and builds newer than HEAD.
    runs = artifacts.api(repo, f"actions/workflows/{workflow}/runs?branch=dev&status=success&per_page={100 if previous else 10}")
    for run in runs["workflow_runs"]:
        if not artifacts.trusted(run, repo, workflow, "dev"):
            continue
        sha = run["head_sha"]
        if subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"]).returncode:
            continue
        # Sphinx follows docs/README.md outside the tree, reads the version
        # from pyproject.toml and generates API pages from the Python package.
        inputs = ["docs", "README.md", "pyproject.toml", "archivebox", ".github/workflows/docs-build.yml"]
        if not previous and subprocess.run(["git", "diff", "--quiet", sha, "HEAD", "--", *inputs]).returncode:
            break
        if "documentation-dirhtml" not in artifacts.names(repo, run):
            continue
        print(f"Using checked dev manual at {sha} from {run['html_url']}", flush=True)
        artifacts.download(repo, run, "documentation-dirhtml", destination)
        (destination / "build.json").write_text(json.dumps({"revision": sha, "generatedAt": run["updated_at"]}))
        return
    if previous:
        raise SystemExit("No checked dev manual available in this branch's history")


if __name__ == "__main__":
    restore(Path(sys.argv[1]), previous="--previous" in sys.argv[2:])
