# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright==1.57.0"]
# ///
"""Check a disposable app host from the other Tailscale device in the gallery."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent


def browser(url, output):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as driver:
        client = driver.chromium.launch(args=["--no-proxy-server"])
        page = client.new_page(viewport={"width": 1360, "height": 900})
        page.set_default_timeout(60000)
        credentials = dict(username=os.environ["ARCHIVEBOX_TEST_USERNAME"], password=os.environ["ARCHIVEBOX_TEST_PASSWORD"])
        result = page.request.post(url + "/api/v1/auth/get_api_token", data=credentials, max_redirects=0)
        if not result.ok or not result.json().get("token"):
            raise RuntimeError("Test server rejected API sign-in")
        listing = page.request.get(url + "/api/v1/core/snapshots?limit=1", headers={"X-ArchiveBox-API-Key": result.json()["token"]}, max_redirects=0)
        if listing.status != 200 or not isinstance(listing.json().get("items"), list):
            raise RuntimeError("Snapshot API returned an invalid list")

        # The gallery should exercise the ordinary browser login, separately
        # from API access. Never send credentials after an origin change.
        page.goto(url + "/admin/login/", wait_until="domcontentloaded")
        if not page.url.startswith(url + "/admin/login/"):
            raise RuntimeError("Sign-in left the Tailscale server")
        form = page.locator("#login-form")
        for name, value in credentials.items():
            form.locator(f'[name="{name}"]').fill(value)
        form.locator('[type="submit"]').click()
        page.wait_for_url(lambda u: u.startswith(url + "/") and "/login/" not in u)
        grid = page.goto(url + "/admin/core/snapshot/grid/", wait_until="domcontentloaded")
        if not grid.ok or not page.url.startswith(url + "/admin/core/snapshot/"):
            raise RuntimeError("Archive did not open on the Tailscale host")
        page.locator('#changelist-search [role="combobox"]').wait_for()
        page.screenshot(path=output / "tailscale-web.png")
        agent = page.goto(url + "/admin/agent/", wait_until="domcontentloaded")
        if not agent.ok or page.url != url + "/admin/agent/":
            raise RuntimeError(f"Agent page returned HTTP {agent.status}")
        welcome = page.locator("#opencode-agent-welcome-dismiss")
        if welcome.is_visible():
            welcome.click()
        frame = page.frame_locator('iframe[title="OpenCode Agent"]')
        frame.get_by_role("button", name="New session", exact=True).first.wait_for(timeout=120000)
        if page.evaluate((HERE / "check_tailscale.js").read_text()) != "ok":
            raise RuntimeError("Agent WebSocket check failed")
        page.screenshot(path=output / "tailscale-agent.png")
        print("PASS: snapshot REST API, archive grid, Agent WebSocket round trip")
        client.close()


def external(args, host):
    peer = args.peer
    if not re.fullmatch(r"gallery-[0-9a-f]{10}-(archivebox|viewer)", peer):
        raise ValueError("Expected the other test device from with_tailscale.py")
    state = json.loads(subprocess.check_output(["docker", "exec", peer, "tailscale", "status", "--json"]))
    if not any(host in p["TailscaleIPs"] for p in state["Peer"].values()):
        raise RuntimeError("The target must be a different device on the disposable tailnet")

    # Chromium and its shell must originate from the same isolated peer.
    # This keeps the test independent of the developer's DNS and VPN.
    dockerfile = """FROM mcr.microsoft.com/playwright/python:v1.57.0-noble
COPY --from=ghcr.io/astral-sh/uv:python3.13-bookworm-slim /usr/local/bin/uv /usr/local/bin/uv
RUN uv run --no-project --with playwright==1.57.0 playwright --version
"""
    image = "archivebox-gallery-browser:1.57.0"
    subprocess.run(["docker", "build", "-qt", image, "-"], text=True, input=dockerfile, check=True)
    subprocess.run(["docker", "run", "--rm", "--network=container:" + peer, "--shm-size=1g",
                    "-e", "ARCHIVEBOX_TEST_USERNAME", "-e", "ARCHIVEBOX_TEST_PASSWORD",
                    "-v", f"{args.monorepo / 'bin'}:/probe:ro", "-v", f"{args.output.resolve()}:/gallery",
                    image, "uv", "run", "--script", "/probe/check_tailscale.py", args.url, "/gallery"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output", type=Path)
    parser.add_argument("--monorepo", type=Path, default=HERE.parent)
    parser.add_argument("--peer")
    args = parser.parse_args()
    request = urlsplit(args.url)
    if request.scheme not in {"http", "https"} or request.username is not None or request.query or request.fragment or request.path not in ("", "/") or ipaddress.ip_address(request.hostname) not in ipaddress.ip_network("100.64.0.0/10"):
        parser.error("Expected the Tailscale IPv4 URL shown in Network access")
    args.output.mkdir(parents=True, exist_ok=True)
    if args.peer:
        external(args, request.hostname)
    else:
        browser(args.url.rstrip("/"), args.output)
