"""Build /opt/runner-cache for a read-only bind mount on Linux x64 CI runners.

Run with uv run --no-project .github/runner-cache.py OUTPUT WORKFLOW... UV_LOCK...
Use trusted workflow files, including composite actions, and their uv.lock files.
Mount the published tree read-only. Set ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE to
/opt/runner-cache/actions and ACTIONS_RUNNER_SYMLINK_CACHED_ACTIONS to true.
"""

import argparse
import hashlib
import io
import re
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen


def cache_action(root: Path, repo: str, sha: str) -> None:
    # Runner.Worker expects one top-level directory under owner_repo/resolvedSHA.
    # Leave mutable refs to the runner. Never seed executable code from a job.
    target = root / "actions" / repo.replace("/", "_") / sha
    if target.is_dir():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        with urlopen(
            f"https://codeload.github.com/{repo}/tar.gz/{sha}", timeout=60
        ) as response:
            with tarfile.open(fileobj=response, mode="r|gz") as archive:
                archive.extractall(temp, filter="data")
        (directory,) = Path(temp).iterdir()
        if not directory.is_dir() or directory.name != f"{repo.split('/')[1]}-{sha}":
            raise ValueError(f"Unexpected archive for {repo}@{sha}")
        Path(temp).chmod(0o755)
        Path(temp).rename(target)


def cache_uv(root: Path, lock: Path) -> None:
    with lock.open("rb") as source:
        uv = next(pkg for pkg in tomllib.load(source)["package"] if pkg["name"] == "uv")
    (wheel,) = [
        w
        for w in uv["wheels"]
        if "-manylinux" in urlsplit(w["url"]).path
        and urlsplit(w["url"]).path.endswith("_x86_64.whl")
    ]
    digest = wheel["hash"].removeprefix("sha256:")
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Expected a locked SHA-256")
    target = root / "ci-uv" / digest
    if target.is_dir():
        return
    with urlopen(wheel["url"], timeout=60) as response:
        data = response.read(wheel["size"] + 1)
    if len(data) != wheel["size"] or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Invalid wheel for {lock}")
    # Publish both binaries together so interruption cannot leave a partial hit.
    target.parent.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=target.parent) as temp,
        zipfile.ZipFile(io.BytesIO(data)) as archive,
    ):
        for name in ("uv", "uvx"):
            binary = Path(temp) / name
            binary.write_bytes(archive.read(f"uv-{uv['version']}.data/scripts/{name}"))
            binary.chmod(0o755)
        Path(temp).chmod(0o755)
        Path(temp).rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", type=Path, nargs="+")
    args = parser.parse_args()
    for source in args.sources:
        if source.name == "uv.lock":
            cache_uv(args.output, source)
        else:
            for repo, sha in re.findall(
                r"(?m)^\s*(?:-\s+)?uses:\s+([\w.-]+/[\w.-]+)(?:/[^@\s]+)?@([0-9a-f]{40})(?=\s|$)",
                source.read_text(),
            ):
                cache_action(args.output, repo, sha)
