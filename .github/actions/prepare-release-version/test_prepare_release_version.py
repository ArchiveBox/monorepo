import importlib.util
import os
import subprocess
import sys
import textwrap
import tomllib
from contextlib import chdir
from pathlib import Path

import pytest


PATH = Path(__file__).with_name("prepare_release_version.py")
SPEC = importlib.util.spec_from_file_location("prepare_release_version", PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


@pytest.mark.parametrize(
    ("version", "scheme", "expected"),
    [
        ("1.2.3", "patch", "1.2.4"),
        ("1.2.3rc9", "rc", "1.2.3rc10"),
        ("1.14.998", "patch", "1.14.999"),
        ("1.14.999", "patch", "1.15.1"),
        ("1.13.1073", "patch", "1.14.1"),
        ("0.9.80rc998", "rc", "0.9.80rc999"),
        ("0.9.80rc999", "rc", "0.9.81rc1"),
        ("0.9.78rc1001", "rc", "0.9.79rc1"),
        ("0.9.999rc999", "rc", "0.10.1rc1"),
    ],
)
def test_increment(version, scheme, expected):
    assert MODULE.increment(version, scheme) == expected


def test_stable_candidate_promotes_rc_and_respects_published_history():
    assert MODULE.stable_candidate("0.9.37rc1", "0.9.36") == "0.9.37"
    assert MODULE.stable_candidate("0.9.37rc1", "0.9.40") == "0.9.40"
    assert MODULE.stable_candidate("0.9.41", "0.9.40") == "0.9.41"
    assert MODULE.stable_candidate("0.9.37rc1", None) == "0.9.37"


def test_next_rc_cycle_moves_past_published_stable():
    assert MODULE.next_rc_after_stable("0.9.35rc657", "0.9.36") == "0.9.37rc1"


def test_next_rc_cycle_starts_after_matching_stable_source():
    assert MODULE.next_rc_after_stable("0.9.36", "0.9.36") == "0.9.37rc1"
    assert MODULE.next_rc_after_stable("0.9.999", "0.9.999") == "0.10.1rc1"


def test_next_rc_cycle_starts_after_stable_source_ahead_of_published_release():
    assert MODULE.next_rc_after_stable("0.9.54", "0.9.53") == "0.9.55rc1"
    assert MODULE.next_rc_after_stable("0.9.54", None) == "0.9.55rc1"


def test_next_rc_cycle_respects_newer_published_stable():
    assert MODULE.next_rc_after_stable("0.9.54", "0.9.56") == "0.9.57rc1"


def test_next_rc_cycle_keeps_rc_when_stable_has_not_passed_it():
    assert MODULE.next_rc_after_stable("0.9.37rc1", "0.9.36") is None


def test_unreleased_version_is_reserved_without_bump():
    assert MODULE.classify("head", MODULE.VersionState()) == "reserve"


def test_candidate_owned_by_head_is_ready():
    assert MODULE.classify("head", MODULE.VersionState(candidate_owner="head")) == "ready"


def test_candidate_owned_by_older_commit_is_occupied():
    assert MODULE.classify("head", MODULE.VersionState(candidate_owner="old")) == "occupied"


def test_registry_version_without_tag_is_occupied():
    assert MODULE.classify("head", MODULE.VersionState(registry_exists=True)) == "occupied"


def test_registry_check_uses_exact_version_json():
    url = MODULE.registry_url("abx-plugins", "1.12.181")
    assert url.startswith("https://pypi.org/pypi/abx-plugins/1.12.181/json?cache_bust=")
    assert "/simple/" not in url


def test_release_tag_on_head_can_be_adopted():
    assert MODULE.classify("head", MODULE.VersionState(release_owner="head", registry_exists=True)) == "reserve"


def test_conflicting_candidate_and_release_owners_fail_closed():
    with pytest.raises(ValueError, match="different commits"):
        MODULE.classify("head", MODULE.VersionState(candidate_owner="one", release_owner="two"))


def test_cascade_leaves_version_selection_to_the_consumer():
    workflow = (PATH.parents[2] / "workflows" / "cascade-release.yml").read_text()
    graph = (PATH.parents[2] / "release-graph.toml").read_text()
    assert "NEXT_VERSION" not in workflow
    assert "bump_version.sh" not in workflow
    assert "version_scheme" not in graph
    assert "time.sleep(10)" in workflow
    assert "pypi.org/pypi" in workflow
    assert "pypi.org/simple" in workflow
    assert "actions/download-artifact" in workflow
    assert "blake2b" in workflow


def test_downloader_cascade_updates_archivebox_development_branch():
    graph = tomllib.loads((PATH.parents[2] / "release-graph.toml").read_text())
    edge = graph["packages"]["abx-dl"]

    assert edge["downstream_repository"] == "ArchiveBox/ArchiveBox"
    assert edge["downstream_branch"] == "dev"


def test_cascade_updates_package_locks_without_rewriting_floating_install_defaults():
    workflow = (PATH.parents[2] / "workflows" / "cascade-release.yml").read_text()

    assert 'LOCK_ARGS=(uv lock --verbose --no-cache --no-sources)' in workflow
    assert "--find-links" not in "\n".join(line for line in workflow.splitlines() if not line.lstrip().startswith("#"))
    assert '--upgrade-package "$requirement"' in workflow
    assert "dockerfile_path.write_text" not in workflow
    assert "setup_path.write_text" not in workflow


@pytest.mark.parametrize("version", ["0.9.73", "0.9.74rc5"])
def test_archivebox_cascade_dispatches_clients_only_for_stable_releases(tmp_path, version):
    root = PATH.parents[3]
    (tmp_path / "coordinator").symlink_to(root, target_is_directory=True)
    workflow = (root / ".github/workflows/cascade-release.yml").read_text()
    resolver = workflow.split("      - name: Resolve dependency edge\n", 1)[1].split("          PY\n", 1)[0]
    source = textwrap.dedent(resolver.split("<<'PY'\n", 1)[1])
    output = tmp_path / "output"
    subprocess.run(
        [sys.executable, "-c", source], cwd=tmp_path, check=True,
        env={**os.environ, "UPSTREAM_PACKAGE": "archivebox", "UPSTREAM_VERSION": version,
             "GITHUB_REPOSITORY": "ArchiveBox/ArchiveBox", "GITHUB_OUTPUT": str(output)},
    )
    actual = dict(line.split("=", 1) for line in output.read_text().splitlines())
    edge = tomllib.loads((root / ".github/release-graph.toml").read_text())["packages"]["archivebox"]
    for key in ("dispatch_repositories", "dispatch_workflows"):
        assert actual[key] == ("" if "rc" in version else ",".join(edge[key]))
    # A stable release can also move :dev. The registry check decides whether
    # these workflows should run, independently of the stable app rollout.
    assert actual["dev_dispatch_repositories"] == "ArchiveBox/archivebox-unkernel,ArchiveBox/ios-archivebox,ArchiveBox/archivebox-windows"
    assert actual["dev_dispatch_workflows"] == "release-live.yml,release.yml,windows.yml"


def test_archivebox_main_requires_a_package_or_image_change(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    def commit(message):
        git("add", "-A")
        git("commit", "-qm", message, "--no-gpg-sign")
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    git("config", "user.name", "ArchiveBox")
    git("config", "user.email", "archivebox@archivebox.io")
    git("remote", "add", "origin", ".")
    project = tmp_path / "pyproject.toml"
    project.write_text('[project]\nname = "archivebox"\nversion = "0.9.77"\nrequires-python = ">=3.11"\n')
    subprocess.run(["uv", "lock", "--offline"], cwd=tmp_path, check=True)
    package = tmp_path / "archivebox"
    package.mkdir()
    (package / "__init__.py").touch()
    stable = commit("Release")
    git("tag", "--no-sign", "v0.9.77")

    def check_unchanged(before):
        output = tmp_path.parent / (tmp_path.name + ".output")
        output.write_text("")
        subprocess.run(
            [sys.executable, str(PATH.resolve())],
            cwd=tmp_path,
            check=True,
            env={
                **os.environ,
                "RELEASE_PACKAGE": "archivebox",
                "RELEASE_BRANCH": "main",
                "RELEASE_TAG_PREFIX": "v",
                "RELEASE_VERSION_SCHEME": "patch",
                "RELEASE_BEFORE": before,
                "GITHUB_OUTPUT": str(output),
            },
        )
        assert output.read_text().splitlines() == ["action=unchanged", "version=0.9.77"]

    before = stable
    for path in (
        "README.md",
        "docs/Install.md",
        "docker-compose.yml",
        "publicsite/screenshots/index.html",
        "archivebox/README.md",
        "archivebox/tests/test_release_workflow.py",
        ".github/pages/marquee.py",
        "bin/generate_ui_screenshot_gallery.py",
        ".github/workflows/screenshots.yml",
    ):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
        after = commit(path)
        check_unchanged(before)
        before = after

    project.write_text(
        project.read_text()
        + '\n[project.urls]\nHomepage = "https://archivebox.io/"\n[tool.ruff]\nline-length = 140\n'
        + '\n[tool.prek]\ndefault_language_version = { python = "python3.13" }\n'
    )
    settings = commit("Update homepage and lint settings")
    check_unchanged(before)
    project.write_text(project.read_text() + "\n[dependency-groups]\ntest = []\n")
    subprocess.run(["uv", "lock", "--offline"], cwd=tmp_path, check=True)
    before = commit("Add a test dependency group")
    check_unchanged(settings)

    # Check a whole push, including a code deletion followed by a docs-only commit.
    (package / "__init__.py").unlink()
    code = commit("Remove package file")
    (tmp_path / "README.md").unlink()
    docs = commit("Remove README")
    check_unchanged(code)
    with chdir(tmp_path):
        assert MODULE.archivebox_release_changed(before, docs)
        assert MODULE.archivebox_release_changed(stable, code)
    git("restore", "--source", stable, "--", "archivebox/__init__.py")
    commit("Restore the published code while keeping documentation")
    check_unchanged(docs)
    project.write_text(project.read_text() + '\n[project.scripts]\narchivebox = "archivebox.cli:main"\n')
    entrypoint = commit("Add the CLI entry point")
    with chdir(tmp_path):
        assert MODULE.archivebox_release_changed("HEAD^", entrypoint)

    (tmp_path / "bin/pdm_build.py").touch()
    hook = commit("Add the package build hook")
    with chdir(tmp_path):
        assert MODULE.archivebox_release_changed(entrypoint, hook)


def test_remote_refs_read_branch_candidates_and_peeled_releases_together(tmp_path):
    # Use a real upload-pack and Git's trace so a second ref advertisement is observable.
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q", "-b", "main")
    git("remote", "add", "origin", ".")
    identity = ("-c", "user.name=ArchiveBox", "-c", "user.email=archivebox@archivebox.io")
    git(*identity, "commit", "-qm", "initial", "--allow-empty", "--no-gpg-sign")
    head = git("rev-parse", "HEAD")
    git(*identity, "tag", "--no-sign", "-a", "v1.9.2", "-m", "release")
    git("tag", "--no-sign", "v1.10.1")
    git("tag", "--no-sign", "release-candidate/1.10.2")
    git("tag", "--no-sign", "v1.10.2rc1")
    trace = tmp_path / "git.trace"
    script = textwrap.dedent(f"""
        import runpy
        module = runpy.run_path({str(PATH.resolve())!r})
        refs = module["remote_refs"]("main")
        assert refs["refs/heads/main"] == {head!r}
        assert refs["refs/tags/release-candidate/1.10.2"] == {head!r}
        assert refs["refs/tags/v1.9.2^{{}}"] == {head!r}
        assert refs["refs/tags/v1.9.2"] != {head!r}
        assert refs["refs/tags/v1.10.1"] == {head!r}
        assert module["latest_stable_version"]("v", refs) == "1.10.1"
    """)
    subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env={**os.environ, "GIT_TRACE": str(trace)}, check=True)
    assert trace.read_text().count("built-in: git ls-remote") == 1
