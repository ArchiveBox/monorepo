"""Get the public Markdown sources at one revision per repository."""

import json
import subprocess
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor


def get(repo):
    root = Path(sys.argv[1]) / repo
    root.mkdir(parents=True, exist_ok=True)
    revision = json.loads(
        subprocess.check_output(
            ["gh", "api", f"repos/ArchiveBox/{repo}/commits/HEAD", "--jq", "{sha:.sha,date:.commit.committer.date}"]
        )
    )
    (root / "revision.json").write_text(json.dumps(revision))
    extras = {"archivebox-browser-extension": ["PRIVACY.md"], "abxpkg": ["docs/provider-caching.md"]}
    for name in ["README.md", *extras.get(repo, [])]:
        (root / name).parent.mkdir(exist_ok=True)
        # Use the authenticated Contents API for the same commit we resolved
        # above. The separate raw CDN has returned 503s during Pages builds.
        data = subprocess.check_output(
            [
                "gh",
                "api",
                "-H",
                "Accept: application/vnd.github.raw+json",
                f"repos/ArchiveBox/{repo}/contents/{name}?ref={revision['sha']}",
            ]
        )
        (root / name).write_bytes(data)


if __name__ == "__main__":
    with ThreadPoolExecutor(5) as pool:
        list(
            pool.map(
                get,
                [
                    "archivebox-browser-extension",
                    "archivebox-chat-bot",
                    "abxpkg",
                    "browser-session-autohealer",
                    "zfs",
                    "rclone",
                    "archivebox-js",
                    "archivebox-wacz-replay",
                    "readability-extractor",
                    "archivebox-proxy",
                    "githubusers",
                ],
            )
        )
