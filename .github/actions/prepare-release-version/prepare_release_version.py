from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path


VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:rc(\d+))?$")


@dataclass(frozen=True)
class VersionState:
    candidate_owner: str | None = None
    release_owner: str | None = None
    registry_exists: bool = False


def increment(version: str, scheme: str) -> str:
    match = VERSION_RE.fullmatch(version)
    if not match:
        raise ValueError(f"Unsupported version: {version}")
    major, minor, patch, rc = match.groups()
    if scheme == "patch" and rc is None:
        # Keep independently released packages below four-digit patch counters.
        # Start the next minor line at .1, preserving monotonic version order.
        if int(patch) >= 999:
            return f"{major}.{int(minor) + 1}.1"
        return f"{major}.{minor}.{int(patch) + 1}"
    if scheme == "rc" and rc is not None:
        # An RC cycle belongs to one patch release. Rolling it forward must
        # also use the stable patch rollover when that component is exhausted.
        if int(rc) >= 999:
            return f"{increment(f'{major}.{minor}.{patch}', 'patch')}rc1"
        return f"{major}.{minor}.{patch}rc{int(rc) + 1}"
    raise ValueError(f"Cannot {scheme}-bump {version}")


def version_key(version: str) -> tuple[int, int, int, int, int]:
    match = VERSION_RE.fullmatch(version)
    if not match:
        raise ValueError(f"Unsupported version: {version}")
    major, minor, patch, rc = match.groups()
    return (int(major), int(minor), int(patch), 0 if rc is not None else 1, int(rc or 0))


def next_rc_after_stable(source: str, stable: str | None) -> str | None:
    """Start an RC cycle after a stable source or published stable release."""
    if "rc" not in source:
        base = max((source, stable or source), key=version_key)
    elif stable is not None and version_key(stable) > version_key(source):
        base = stable
    else:
        return None
    return f"{increment(base, 'patch')}rc1"


def stable_candidate(source: str, latest_stable: str | None) -> str:
    """Promote RC source and avoid going behind the published stable line."""
    candidate = source.split("rc", 1)[0]
    return max((candidate, latest_stable or candidate), key=version_key)


def classify(head: str, state: VersionState) -> str:
    owners = {owner for owner in (state.candidate_owner, state.release_owner) if owner}
    if len(owners) > 1:
        raise ValueError("Candidate and release tags point to different commits")
    if state.candidate_owner == head:
        return "ready"
    if state.release_owner == head:
        return "reserve"
    if owners or state.registry_exists:
        return "occupied"
    return "reserve"


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def archivebox_build_settings(revision: str) -> dict:
    config = tomllib.loads(git("show", f"{revision}:pyproject.toml"))
    # Ignore documentation, test groups and developer tools in the same file
    # as the package's entry points, dependencies and build configuration.
    for key in ("urls", "readme", "authors", "description", "classifiers", "keywords"):
        config["project"].pop(key, None)
    config.pop("dependency-groups", None)
    for key in ("bumpver", "codespell", "coverage", "prek", "pyright", "pytest", "ruff", "ty"):
        config.get("tool", {}).pop(key, None)
    return {key: value for key, value in config.items() if value}


def archivebox_dependencies(revision: str) -> bytes:
    # The lock also contains test and documentation tools. Let uv resolve
    # markers and transitive dependencies from the lock, including all extras.
    with tempfile.TemporaryDirectory() as directory:
        for filename in ("pyproject.toml", "uv.lock"):
            Path(directory, filename).write_text(git("show", f"{revision}:{filename}"))
        return subprocess.check_output(
            ["uv", "export", "--frozen", "--offline", "--no-dev", "--all-extras", "--no-header", "--no-annotate"],
            cwd=directory,
        )


def archivebox_release_changed(before: str, head: str) -> bool:
    # Compose configures an existing image. Only changes to the server package
    # or image itself should reserve a new stable version. Include deletions
    # even when Git would detect a rename into docs or tests.
    paths = set(
        git(
            "diff",
            "--no-renames",
            "--name-only",
            before,
            head,
            "--",
            "archivebox/",
            "etc/sonic.cfg",
            "etc/package.json",
            "pyproject.toml",
            "uv.lock",
            # Stable releases can still be built from the previous hook location.
            "pdm_build.py",
            "bin/pdm_build.py",
            "Dockerfile",
            ".dockerignore",
            "bin/docker_entrypoint.sh",
            "bin/docker_healthcheck.py",
            ":!**/tests/**",
            ":!**/README.md",
            ":!archivebox/.flake8",
        ).splitlines()
    )
    if paths - {"pyproject.toml", "uv.lock"}:
        return True
    if "pyproject.toml" in paths and archivebox_build_settings(before) != archivebox_build_settings(head):
        return True
    return "uv.lock" in paths and archivebox_dependencies(before) != archivebox_dependencies(head)


def remote_refs(branch: str) -> dict[str, str]:
    # One advertisement keeps candidate and release ownership consistent while
    # other jobs publish tags. Include peeled annotated tags as well as lightweight tags.
    lines = git("ls-remote", "origin", f"refs/heads/{branch}", "refs/tags/*").splitlines()
    return {ref: oid for oid, ref in (line.split() for line in lines)}


def latest_stable_version(tag_prefix: str, refs: dict[str, str]) -> str | None:
    versions = []
    for ref in refs:
        match = re.fullmatch(rf"refs/tags/{re.escape(tag_prefix)}(\d+\.\d+\.\d+)", ref)
        if match:
            versions.append(match.group(1))
    return max(versions, key=version_key) if versions else None


def registry_url(package: str, version: str) -> str:
    return f"https://pypi.org/pypi/{package}/{version}/json?cache_bust={time.time_ns()}"


def registry_exists(package: str, version: str) -> bool:
    request = urllib.request.Request(
        registry_url(package, version),
        headers={"Cache-Control": "no-cache, no-store, max-age=0", "Pragma": "no-cache"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20):
            return True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise


def state_for(package: str, version: str, tag_prefix: str, refs: dict[str, str]) -> VersionState:
    return VersionState(
        candidate_owner=refs.get(f"refs/tags/release-candidate/{version}"),
        release_owner=refs.get(f"refs/tags/{tag_prefix}{version}^{{}}")
        or refs.get(f"refs/tags/{tag_prefix}{version}"),
        registry_exists=registry_exists(package, version),
    )


def output(**values: str) -> None:
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as stream:
        for key, value in values.items():
            print(f"{key}={value}", file=stream)


def main() -> None:
    package = os.environ["RELEASE_PACKAGE"]
    branch = os.environ["RELEASE_BRANCH"]
    tag_prefix = os.environ["RELEASE_TAG_PREFIX"]
    scheme = os.environ["RELEASE_VERSION_SCHEME"]
    head = git("rev-parse", "HEAD")
    refs = remote_refs(branch)
    remote_head = refs.get(f"refs/heads/{branch}")
    source_version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    version = source_version
    if not VERSION_RE.fullmatch(version):
        raise SystemExit(f"Unsupported source version: {version}")
    if remote_head != head:
        output(action="stale", version=version, candidate_tag=f"release-candidate/{version}")
        return

    stable_version = latest_stable_version(tag_prefix, refs)
    if package == "archivebox" and branch == "main":
        # Compare the whole push so a docs-only commit cannot retry an earlier
        # failed release. Restoring the published code must not bump it either.
        before = os.environ["RELEASE_BEFORE"]
        if not archivebox_release_changed(before, head) or (
            stable_version and not archivebox_release_changed(f"refs/tags/{tag_prefix}{stable_version}", head)
        ):
            print("No stable ArchiveBox package or image changes. Keeping the current version.")
            output(action="unchanged", version=version)
            return

    # Reservation can accept a manually chosen, still-unused source version.
    # Apply the same bounds there so an oversized counter cannot bypass the
    # increment rules merely because no tag or registry release exists yet.
    _, _, patch, rc = VERSION_RE.fullmatch(version).groups()
    if int(patch) >= 1000 or int(rc or 0) >= 1000:
        version = increment(version.split("rc", 1)[0], "patch") + ("rc1" if rc is not None else "")
    if scheme == "patch":
        version = stable_candidate(version, stable_version)
    version_after_stable = next_rc_after_stable(version, stable_version) if scheme == "rc" else None
    if version_after_stable is not None:
        version = version_after_stable
        while classify(head, state_for(package, version, tag_prefix, refs)) == "occupied":
            version = increment(version, scheme)
        action = "bump"
    else:
        action = classify(head, state_for(package, version, tag_prefix, refs))
    while action == "occupied":
        version = increment(version, scheme)
        action = classify(head, state_for(package, version, tag_prefix, refs))
    output(
        action="bump" if version != source_version else action,
        version=version,
        candidate_tag=f"release-candidate/{version}",
    )


if __name__ == "__main__":
    main()
