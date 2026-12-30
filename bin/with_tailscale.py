# /// script
# requires-python = ">=3.11"
# ///
"""Run a gallery command in its own disposable tailnet. Only use fresh CI hosts."""

import argparse
from contextlib import ExitStack
from ipaddress import ip_address, ip_network
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import urllib.request

HERE = Path(__file__).resolve().parent
TAILSCALE = "tailscale/tailscale:v1.104.7"
HEADSCALE = "headscale/headscale:0.28.0"
ARCHIVEBOX = os.environ.get("ARCHIVEBOX_TEST_IMAGE", "archivebox/archivebox:dev-unstable")
CONTROL = """server_url: http://control:8080
listen_addr: 0.0.0.0:8080
noise:
  private_key_path: /var/lib/headscale/noise_private.key
prefixes:
  v4: 100.64.0.0/10
  v6: fd7a:115c:a1e0::/48
database:
  type: sqlite
  sqlite:
    path: /var/lib/headscale/db.sqlite
derp:
  urls: ["https://controlplane.tailscale.com/derpmap/default"]
dns:
  magic_dns: false
  override_local_dns: false
disable_check_updates: true
logtail:
  enabled: false
"""


def command(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def docker(*args, **kwargs):
    return command("docker", *args, **kwargs)


def remove(*args):
    subprocess.run(["docker", *args], stdout=subprocess.DEVNULL, check=False)


def wait_ready(check, message):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except (OSError, subprocess.CalledProcessError):
            pass
        time.sleep(1)
    raise RuntimeError(message)


def run(args, cleanup):
    # Only the per-test Headscale instance issues keys. An existing client
    # must never change accounts or donate its route to a gallery test.
    if not args.containers and not args.mobile:
        if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
            raise RuntimeError("Native tests require a disposable GitHub-hosted runner")
        state = subprocess.run(["tailscale", "status", "--json"], text=True, capture_output=True)
        if json.loads(state.stdout).get("BackendState") != "NeedsLogin":
            raise RuntimeError("A fresh Tailscale client is required")

    name = "gallery-" + secrets.token_hex(5)
    directory = Path(cleanup.enter_context(tempfile.TemporaryDirectory()))
    config = directory / "config.yaml"
    config.write_text(CONTROL)
    docker("network", "create", name)
    cleanup.callback(remove, "network", "rm", name)

    def start(suffix, *options, env=None):
        container = f"{name}-{suffix}"
        # Docker also keeps a stopped container when startup fails after create.
        cleanup.callback(remove, "rm", "-fv", container)
        docker("run", "-d", "--name", container, *options, env=env)
        return container

    control = start("control", "--network", name, "--network-alias", "control", "-p", "127.0.0.1::8080",
                    "-v", f"{config}:/etc/headscale/config.yaml:ro", HEADSCALE, "serve")
    port = docker("port", control, "8080/tcp").split(":")[-1]
    local_url = f"http://127.0.0.1:{port}"
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    wait_ready(lambda: direct.open(local_url + "/health", timeout=2).status == 200, "Headscale did not start")

    def hs(*options):
        return json.loads(docker("exec", control, "headscale", *options, "-o", "json"))

    user = hs("users", "create", "archivebox")

    def join_key():
        return hs("preauthkeys", "create", "--user", str(user["id"]), "--expiration", "10m")["key"]

    def node(role):
        peer = start(role, "--hostname", role, "--network", name, "--cap-add", "NET_ADMIN",
                     "--device", "/dev/net/tun", "--entrypoint", "tailscaled", TAILSCALE,
                     "--state=mem:", "--no-logs-no-support")
        wait_ready(lambda: docker("exec", peer, "test", "-S", "/var/run/tailscale/tailscaled.sock", stderr=subprocess.DEVNULL) == "", "tailscaled did not start")
        # Keep short-lived keys out of shell histories and process arguments.
        docker("exec", "-i", peer, "tailscale", "up", "--login-server=http://control:8080",
               "--auth-key=file:/dev/stdin", "--accept-dns=false", "--timeout=30s", input=join_key())
        ip = docker("exec", peer, "tailscale", "ip", "-4")
        if ip_address(ip) not in ip_network("100.64.0.0/10"):
            raise RuntimeError("Missing Tailscale address")
        return peer, ip

    peer, address = node("archivebox")
    url = "http://" + address + ":5797"
    env = {**os.environ, "ARCHIVEBOX_TEST_MONOREPO": str(HERE.parent),
           "ARCHIVEBOX_TEST_PEER": peer, "ARCHIVEBOX_TEST_DOCKER_URL": url,
           "ARCHIVEBOX_TEST_USERNAME": "admin", "ARCHIVEBOX_TEST_PASSWORD": secrets.token_urlsafe(24)}
    if args.containers:
        viewer, _ = node("viewer")
        env["ARCHIVEBOX_TEST_VIEWER"] = viewer
    elif args.mobile:
        env.update(ARCHIVEBOX_TEST_CONTROL=control, ARCHIVEBOX_TEST_CONTROL_URL=local_url, ARCHIVEBOX_TEST_JOIN_KEY=join_key())
    else:
        keyfile = directory / "auth"
        keyfile.write_text(join_key())
        cli = ["tailscale"] if os.name == "nt" else ["sudo", "tailscale"]
        cleanup.callback(subprocess.run, [*cli, "logout"])
        try:
            command(*cli, "up", "--login-server=" + local_url, "--auth-key=file:" + str(keyfile),
                    "--accept-dns=false", "--timeout=30s")
        finally:
            keyfile.unlink()

    # Share only this peer's network. The application has a new anonymous
    # data volume and no host port, production account, or inherited proxy.
    server = start("server", "--network", "container:" + peer, "-e", "ADMIN_USERNAME", "-e", "ADMIN_PASSWORD",
                   "-e", "WEB_CONCURRENCY=2", "-e", "OPENCODE_ENABLED=True", "-e", "PUBLIC_INDEX=True",
                   "-e", "SERVER_SECURITY_MODE=safe-onedomain-nojsreplay", "-e", "ALLOWED_HOSTS=" + address + ",localhost,127.0.0.1",
                   "-e", "BASE_URL=" + url, ARCHIVEBOX,
                   env={**os.environ, "ADMIN_USERNAME": env["ARCHIVEBOX_TEST_USERNAME"], "ADMIN_PASSWORD": env["ARCHIVEBOX_TEST_PASSWORD"]})
    try:
        def ready():
            status = docker("inspect", "--format={{.State.Status}}", server)
            if status != "running":
                raise RuntimeError(f"ArchiveBox container {status} during startup")
            return docker("exec", server, "curl", "--max-time", "3", "-fsS", "-o", "/dev/null",
                          url + "/health/", stderr=subprocess.DEVNULL) == ""

        wait_ready(ready, "ArchiveBox did not start")
        auth = json.dumps({"username": env["ARCHIVEBOX_TEST_USERNAME"], "password": env["ARCHIVEBOX_TEST_PASSWORD"]})
        response = docker("exec", "-i", server, "curl", "-fsS", "--json", "@-", url + "/api/v1/auth/get_api_token", input=auth)
        env["ARCHIVEBOX_TEST_API_TOKEN"] = json.loads(response)["token"]
        print("Disposable ArchiveBox ready at", url, flush=True)
        subprocess.run(args.command, check=True, env=env)
    finally:
        print("Removing disposable test devices and collection", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--containers", action="store_true", help="Run both devices in Docker")
    kind.add_argument("--mobile", action="store_true", help="Join a test device using the local control URL")
    parser.add_argument("command", nargs="+")
    with ExitStack() as cleanup:
        run(parser.parse_args(), cleanup)
